# Kutoon (咕咚汉化): AI manhwa and manga translator

[中文](README.md) · **English** · Website: <https://kutoon-team.github.io/kutoon/en/>

Kutoon is a free, non-profit, open-source **AI comic translator** that turns Korean webtoons (manhwa) and Japanese manga
into Simplified or Traditional Chinese. It detects speech bubbles and sound effects, runs OCR on the
original text, translates and polishes it with AI, erases the original lettering (inpainting) and
typesets the translation back into the page. Translate with AI or by hand: detection, cleaning,
typesetting, editing and export run on your computer and **work offline**.

<!-- Preview: before/after pages (docs/images/before.jpg, after.jpg) and an editor GIF.
     Use only images you may publish; alt text like "Kutoon manhwa translation before and after". -->

## Two ways to work

Chosen per work:

- **AI-assisted**: detect → review → OCR → clean → glossary → draft → polish → export. Cleaning runs right after
  OCR and the translation is lettered as soon as it exists; you review and adjust.
- **Translated by hand**: detect → review → clean → export. You type the translation and see it lettered live;
  fully offline, no API key.

## Features

- **Bubble and SFX detection** tuned for long vertical webtoon strips, with manual review.
- **Comic OCR** for Korean, Japanese and English, including hand-drawn sound effects and vertical Japanese.
- **AI translation**: optional local draft model (Hy-MT3-7B on llama.cpp), polished by DeepSeek with the
  whole chapter as context; sound effects are translated from their text, or from the picture with Gemini or Qwen.
- **Glossary** of character names and terms, shared across the chapters of a work.
- **Text removal**: solid fill for plain bubbles, LaMa inpainting for artwork, plus a repair brush.
- **Typesetting** shaped to each bubble; sound effects keep the original angle and colour; vertical text for manga.
- **Editor**: per-bubble text, size, line breaks, position and rotation; re-translate one line; find and replace.
- **Batch** detection and translation over many chapters; export to JPG, PNG or WebP.

## Platforms

| Platform | Status |
|---|---|
| macOS (Apple silicon) | Available, macOS 14+ · [Download v0.1.1](https://github.com/kutoon-team/kutoon/releases/download/v0.1.1/Kutoon_0.1.1_aarch64.dmg) |
| Windows 10 22H2 / 11 (64-bit) | Available · [Download v0.1.1](https://github.com/kutoon-team/kutoon/releases/download/v0.1.1/Kutoon_0.1.1_x64-setup.exe) |

## Download and install

Installers are on [Releases](https://github.com/kutoon-team/kutoon/releases): `Kutoon_<version>_aarch64.dmg` for
macOS, `Kutoon_<version>_x64-setup.exe` for Windows. The engine is included (no Python to install); models are
downloaded from the app when needed. You can also run it from source: see [docs/development.md](docs/development.md).

The installers are **not signed yet**, so the system stops them the first time:

- **macOS**: open the dmg and drag Kutoon to Applications. In Terminal, run
  `xattr -cr /Applications/Kutoon.app`, then open Kutoon (otherwise macOS says it is damaged or from an
  unidentified developer).
- **Windows**: run setup.exe. When "Windows protected your PC" appears, click "More info" → "Run anyway". It
  installs for the current user and needs no administrator rights.

AI translation uses your own
DeepSeek API key (Gemini or Qwen optional); translating by hand is fully offline and needs no key. Keys stay on
your computer and Kutoon collects no data.

## License

Kutoon is a non-profit project and never charges anything. Code under [AGPL-3.0](LICENSE), every feature
free. Official builds mark exported pages; a free activation code (Settings → License) removes the mark.
Use without AGPL obligations (closed source, network service) is also licensed for free on request:
see [LICENSING.md](LICENSING.md). Names and logo: [TRADEMARK.md](TRADEMARK.md).

Translate only content you have the right to translate. Kutoon cannot download comics from websites,
and during AI translation its minors safety check cannot be turned off.

Contributing: [CONTRIBUTING.md](CONTRIBUTING.md).
