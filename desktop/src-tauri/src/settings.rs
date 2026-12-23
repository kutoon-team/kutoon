//! What the user sets: API keys in `secrets.json` (this account only), everything else in
//! `settings.json`, both in the app's config folder. Both reach the engine
//! as environment variables at launch; the interface only learns whether a key is set.

use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::{Mutex, OnceLock};

use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Manager};

const SERVICE: &str = "com.kutoon.desktop";

/// The keys the interface may set, and the engine variable each one becomes.
pub const SECRETS: &[(&str, &str)] = &[
    ("deepseek-api-key", "COMIC_DEEPSEEK_API_KEY"),
    ("gemini-api-key", "COMIC_GEMINI_API_KEY"),
    ("dashscope-api-key", "COMIC_DASHSCOPE_API_KEY"),
];

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", default)]
pub struct Settings {
    /// "zh" | "en"
    pub language: String,
    /// "local": local model drafts, DeepSeek polishes; "none": DeepSeek translates directly.
    pub draft_backend: String,
    pub deepseek_base: String,
    pub extract_model: String,
    pub polish_model: String,
    pub gemini_model: String,
    /// 去字: lettering on the artwork redrawn by the generative model (when installed).
    pub generative_clean: bool,
    /// "system" | "light" | "dark"
    pub appearance: String,
    /// The first-run guide was finished or skipped.
    pub onboarded: bool,
    /// "high" | "standard" | "light", or "" to follow the recommendation.
    pub tier: String,
    /// "jpg" | "png" | "webp"
    pub export_format: String,
    pub export_quality: u8,
    /// Draw the 咕咚汉化 mark on exported pages.
    pub export_watermark: bool,
    /// Works opened lately (folders), most recent first.
    pub recent: Vec<String>,
    /// Where imported models are copied; "" = the default folder.
    pub models_dir: String,
    /// Reading SFX from the picture: "gemini" | "qwen" | "" (whichever has a key).
    pub sfx_provider: String,
    /// AI redraw when erasing lettering: "gemini" (Nano Banana) | "qwen" | "".
    pub erase_provider: String,
    pub qwen_vl_model: String,
    pub qwen_image_model: String,
    /// Style sheets the user saved as presets ({name, styles, rules}), offered for any work.
    pub style_presets: Vec<serde_json::Value>,
}

impl Default for Settings {
    fn default() -> Self {
        Self {
            language: "zh".into(),
            draft_backend: "local".into(),
            deepseek_base: "https://api.deepseek.com".into(),
            extract_model: "deepseek-chat".into(),
            polish_model: "deepseek-reasoner".into(),
            gemini_model: "gemini-3.8-flash".into(),
            generative_clean: true,
            appearance: "system".into(),
            onboarded: false,
            tier: String::new(),
            export_format: "jpg".into(),
            export_quality: 92,
            export_watermark: true,
            recent: Vec::new(),
            models_dir: String::new(),
            sfx_provider: String::new(),
            erase_provider: String::new(),
            qwen_vl_model: "qwen3-vl-plus".into(),
            qwen_image_model: QWEN_IMAGE_MODEL.into(),
            style_presets: Vec::new(),
        }
    }
}

fn path(app: &AppHandle) -> Option<PathBuf> {
    app.path().app_config_dir().ok().map(|d| d.join("settings.json"))
}

/// Qwen's image editing model by default. 百炼 retired qwen-image-2.0-pro (2026-12): a setting
/// still holding that old default follows the new one; a model picked by hand is kept.
const QWEN_IMAGE_MODEL: &str = "qwen-image-2.1-pro";
const RETIRED_QWEN_IMAGE_MODELS: &[&str] = &["qwen-image-2.0-pro"];

pub fn load(app: &AppHandle) -> Settings {
    let mut settings: Settings = path(app)
        .and_then(|p| std::fs::read_to_string(p).ok())
        .and_then(|text| serde_json::from_str(&text).ok())
        .unwrap_or_default();
    if RETIRED_QWEN_IMAGE_MODELS.contains(&settings.qwen_image_model.as_str()) {
        settings.qwen_image_model = QWEN_IMAGE_MODEL.into();
    }
    settings
}

pub fn save(app: &AppHandle, settings: &Settings) -> Result<(), String> {
    let p = path(app).ok_or("没有配置目录")?;
    if let Some(dir) = p.parent() {
        std::fs::create_dir_all(dir).map_err(|e| e.to_string())?;
    }
    let text = serde_json::to_string_pretty(settings).map_err(|e| e.to_string())?;
    std::fs::write(p, text).map_err(|e| format!("无法保存设置：{e}"))
}

/// The API keys live in `secrets.json` next to `settings.json` (user's choice, 2026-12-23: no
/// keychain prompt to frighten anyone), readable by this account only, apart from the settings so
/// sharing those never shares a key. Read once per launch and kept in memory. The keychain is read
/// a last time, to move keys an earlier version stored there.
static SECRETS_FILE: OnceLock<PathBuf> = OnceLock::new();
static KEYS: Mutex<Option<HashMap<String, String>>> = Mutex::new(None);

/// Where the keys are kept: called once at startup.
pub fn init(app: &AppHandle) {
    if let Ok(dir) = app.path().app_config_dir() {
        let _ = SECRETS_FILE.set(dir.join("secrets.json"));
    }
}

fn known(name: &str) -> Result<(), String> {
    if SECRETS.iter().any(|(n, _)| *n == name) {
        Ok(())
    } else {
        Err(format!("未知的密钥：{name}"))
    }
}

/// The stored keys, from memory after the first read.
fn keys() -> HashMap<String, String> {
    let mut cache = KEYS.lock().unwrap();
    if let Some(keys) = cache.as_ref() {
        return keys.clone();
    }
    let keys = match SECRETS_FILE.get().and_then(|p| std::fs::read_to_string(p).ok()) {
        Some(text) => serde_json::from_str(&text).unwrap_or_default(),
        None => {
            // No file yet: once, what an earlier version kept in the keychain. Refused or empty,
            // the keys just show as not set; the file is written either way, so it is never
            // asked again.
            let keys = from_keychain();
            if write(&keys).is_ok() {
                forget_keychain();
            }
            keys
        }
    };
    *cache = Some(keys.clone());
    keys
}

const KEYCHAIN_ITEM: &str = "api-keys";

fn from_keychain() -> HashMap<String, String> {
    let entry = |name: &str| keyring::Entry::new(SERVICE, name).ok();
    if let Some(text) = entry(KEYCHAIN_ITEM).and_then(|e| e.get_password().ok()) {
        return serde_json::from_str(&text).unwrap_or_default();
    }
    // Older still: one item per key.
    let mut keys = HashMap::new();
    for (name, _) in SECRETS {
        if let Some(value) = entry(name).and_then(|e| e.get_password().ok()) {
            if !value.trim().is_empty() {
                keys.insert((*name).to_string(), value.trim().to_string());
            }
        }
    }
    keys
}

fn forget_keychain() {
    for name in std::iter::once(KEYCHAIN_ITEM).chain(SECRETS.iter().map(|(n, _)| *n)) {
        if let Ok(entry) = keyring::Entry::new(SERVICE, name) {
            let _ = entry.delete_credential();
        }
    }
}

/// Written whole, through a temporary file, readable by this account only (0600 on macOS; on
/// Windows the user's own folder already is).
fn write(keys: &HashMap<String, String>) -> Result<(), String> {
    let path = SECRETS_FILE.get().ok_or("没有配置目录")?;
    if let Some(dir) = path.parent() {
        std::fs::create_dir_all(dir).map_err(|e| e.to_string())?;
    }
    let text = serde_json::to_string_pretty(keys).map_err(|e| e.to_string())?;
    let temporary = path.with_extension("json.tmp");
    let mut options = std::fs::OpenOptions::new();
    options.write(true).create(true).truncate(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.mode(0o600);
    }
    let mut file = options.open(&temporary).map_err(|e| format!("无法保存密钥：{e}"))?;
    use std::io::Write as _;
    file.write_all(text.as_bytes()).map_err(|e| format!("无法保存密钥：{e}"))?;
    file.sync_all().ok();
    drop(file);
    std::fs::rename(&temporary, path).map_err(|e| format!("无法保存密钥：{e}"))
}

pub fn secret(name: &str) -> Option<String> {
    known(name).ok()?;
    keys().get(name).cloned().filter(|s| !s.trim().is_empty())
}

pub fn set_secret(name: &str, value: &str) -> Result<(), String> {
    known(name)?;
    let mut keys = keys();
    if value.trim().is_empty() {
        keys.remove(name);
    } else {
        keys.insert(name.to_string(), value.trim().to_string());
    }
    write(&keys)?;
    *KEYS.lock().unwrap() = Some(keys);
    Ok(())
}

/// The engine's environment for these settings and the stored keys.
pub fn environment(settings: &Settings) -> Vec<(String, String)> {
    let mut env = vec![
        ("COMIC_DRAFT_BACKEND".into(), settings.draft_backend.clone()),
        ("COMIC_DEEPSEEK_BASE".into(), settings.deepseek_base.clone()),
        ("COMIC_DEEPSEEK_MODEL".into(), settings.extract_model.clone()),
        ("COMIC_POLISH_MODEL".into(), settings.polish_model.clone()),
        ("COMIC_GEMINI_MODEL".into(), settings.gemini_model.clone()),
        ("COMIC_CLEAN_GENERATIVE".into(), if settings.generative_clean { "1" } else { "0" }.into()),
    ];
    for (variable, value) in [
        ("COMIC_SFX_PROVIDER", &settings.sfx_provider),
        ("COMIC_ERASE_PROVIDER", &settings.erase_provider),
        ("COMIC_QWEN_VL_MODEL", &settings.qwen_vl_model),
        ("COMIC_QWEN_IMAGE_MODEL", &settings.qwen_image_model),
    ] {
        if !value.trim().is_empty() {
            env.push((variable.into(), value.trim().into()));
        }
    }
    if !settings.models_dir.trim().is_empty() {
        env.push(("COMIC_ENGINE_MODELS_DIR".into(), settings.models_dir.trim().into()));
    }
    for (name, variable) in SECRETS {
        if let Some(value) = secret(name) {
            env.push(((*variable).into(), value));
        }
    }
    env
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn keys_are_kept_in_a_file_only_this_account_reads() {
        let dir = std::env::temp_dir().join(format!("kutoon-secrets-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("secrets.json");
        std::fs::write(&path, "{}").unwrap(); // present: the keychain is never read
        SECRETS_FILE.set(path.clone()).unwrap();

        set_secret("deepseek-api-key", " sk-test ").unwrap();
        assert_eq!(secret("deepseek-api-key").as_deref(), Some("sk-test"));
        let stored: HashMap<String, String> = serde_json::from_str(&std::fs::read_to_string(&path).unwrap()).unwrap();
        assert_eq!(stored.get("deepseek-api-key").map(String::as_str), Some("sk-test"));
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            assert_eq!(std::fs::metadata(&path).unwrap().permissions().mode() & 0o777, 0o600);
        }

        set_secret("deepseek-api-key", "").unwrap();
        assert_eq!(secret("deepseek-api-key"), None);
        assert!(set_secret("other", "x").is_err(), "unknown names are refused");
        std::fs::remove_dir_all(dir).ok();
    }
}
