//! What the user sets: API keys in the system's secure store (Keychain, Windows Credential
//! Manager), everything else in `settings.json` in the app's config folder. Both reach the engine
//! as environment variables at launch; the interface only learns whether a key is set.

use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::Mutex;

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

/// All the keys in ONE keychain item (a JSON object), read once per launch and kept in memory:
/// each read of a keychain item can ask for the login password (an unsigned build is asked again
/// for every new version), so one item and one read keep it to a single prompt.
const KEYS_ITEM: &str = "api-keys";

static KEYS: Mutex<Option<HashMap<String, String>>> = Mutex::new(None);

fn known(name: &str) -> Result<(), String> {
    if SECRETS.iter().any(|(n, _)| *n == name) {
        Ok(())
    } else {
        Err(format!("未知的密钥：{name}"))
    }
}

fn item(name: &str) -> Result<keyring::Entry, String> {
    keyring::Entry::new(SERVICE, name).map_err(|e| e.to_string())
}

/// The stored keys, from memory after the first read. The first read of a version that kept one
/// item per key moves them into the single item.
fn keys() -> HashMap<String, String> {
    let mut cache = KEYS.lock().unwrap();
    if let Some(keys) = cache.as_ref() {
        return keys.clone();
    }
    let keys = match item(KEYS_ITEM).and_then(|e| e.get_password().map_err(|e| e.to_string())) {
        Ok(text) => serde_json::from_str(&text).unwrap_or_default(),
        Err(_) => migrate(),
    };
    *cache = Some(keys.clone());
    keys
}

/// One item per key (up to 0.1.0 development builds) into the single item, once.
fn migrate() -> HashMap<String, String> {
    let mut keys = HashMap::new();
    for (name, _) in SECRETS {
        if let Ok(entry) = item(name) {
            if let Ok(value) = entry.get_password() {
                if !value.trim().is_empty() {
                    keys.insert((*name).to_string(), value.trim().to_string());
                }
            }
        }
    }
    if !keys.is_empty() && write(&keys).is_ok() {
        for (name, _) in SECRETS {
            if let Ok(entry) = item(name) {
                let _ = entry.delete_credential();
            }
        }
    }
    keys
}

fn write(keys: &HashMap<String, String>) -> Result<(), String> {
    let entry = item(KEYS_ITEM)?;
    if keys.is_empty() {
        return match entry.delete_credential() {
            Ok(()) | Err(keyring::Error::NoEntry) => Ok(()),
            Err(err) => Err(err.to_string()),
        };
    }
    let text = serde_json::to_string(keys).map_err(|e| e.to_string())?;
    entry.set_password(&text).map_err(|err| format!("无法保存到系统钥匙串：{err}"))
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
