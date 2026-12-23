# Security / 安全

Please report vulnerabilities privately through GitHub's "Report a vulnerability" (Security tab),
not in a public issue. / 请通过 GitHub 仓库 Security 页的「Report a vulnerability」私下报告漏洞，不要发公开 Issue。

Kutoon collects no telemetry. API keys stay on your machine, in a file of the app's own data folder that only your user account can read (`secrets.json`, kept apart from the settings). The engine listens
on 127.0.0.1 only and requires a per-launch token.
Kutoon 不收集任何数据；API Key 只保存在本机：存在软件数据目录里单独的 `secrets.json`，只有你的系统账户能读，和普通设置分开存放；引擎只监听 127.0.0.1，并要求每次启动生成的令牌。
