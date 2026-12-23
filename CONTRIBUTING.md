# Contributing / 贡献

Thank you for helping! / 感谢参与！

- **Issues**: bugs and ideas go to GitHub Issues. Please attach the engine log
  (`~/Library/Logs/Kutoon/engine.log`) after checking it holds nothing private, and never attach
  pages of copyrighted comics. / 问题与建议请提交 GitHub Issue。附上引擎日志前请自行检查，不要附带受版权保护的漫画页面。
- **Contributor License Agreement (CLA)**: Kutoon is a non-profit project under AGPL-3.0, and on request
  it also grants free licenses without AGPL obligations (see `LICENSING.md`). Before a pull
  request is merged you sign the CLA (the bot asks on your first PR); it lets the project offer your
  contribution under both. You keep the copyright of your work.
  / 本项目为纯公益项目，以 AGPL-3.0 开源，并可应申请免费授予不承担 AGPL 义务的授权（见
  `LICENSING.md`）。PR 合并前需签署 CLA（首次提交 PR 时机器人会提示），以便项目在这两种授权下
  提供你的贡献；你的作品版权仍归你。
- **Checks**: `make test` (engine + app) and `make lint` must pass. New dependencies, models and fonts
  must have a license that allows commercial redistribution (no GPL/AGPL code, no non-commercial
  models); list them in `THIRD_PARTY_NOTICES.md`.
  / `make test` 与 `make lint` 必须通过。新增依赖、模型、字体须允许商业再分发，并写入 `THIRD_PARTY_NOTICES.md`。
- **Content**: no features that download or scrape comics from websites; the minors safety check
  stays mandatory. / 不接受从网站下载或抓取漫画的功能；未成年人内容安全检查必须保留。
