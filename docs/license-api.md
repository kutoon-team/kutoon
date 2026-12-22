# 咕咚汉化授权：接口与数据约定

服务器（fav_pro 的 console，经网站 www.kutoon.com 转发）负责签发授权，桌面软件（Kutoon 引擎）负责离线验证。本文是两边的约定；软件端已按此实现（`engine/src/kutoon_engine/license.py`）。

## 1. 原则

- 软件的所有功能都不需要授权；授权只用来去掉导出图片上的「咕咚汉化」水印。
- 授权在软件外售卖。卖出后由后台生成**授权码**发给买家；买家在软件里输入授权码联网激活一次，之后离线可用。不方便联网时，后台也可以直接签发**授权文件**发给买家导入。
- 授权文件由服务器用 Ed25519 私钥签名，软件内置公钥离线验签。私钥只在服务器。
- 档位：`personal`（个人版，**1 台**电脑）、`commercial`（商用，台数按单设置）、`oem`（集成 / SaaS，单独洽谈）。
- 有效期：两种都支持。`expires_at` 为空表示永久授权（只限 `max_major` 大版本）；填日期则为订阅，到期后软件恢复水印，续费后用户点「刷新授权」拿新文件。

## 2. 授权文件

一个 JSON 文本（UTF-8）：

```json
{"payload": "<base64url(无填充) 的正文字节>", "signature": "<base64url(无填充) 的签名>", "kid": "k1"}
```

- **正文**是 UTF-8 编码的 JSON 对象，签名对象就是这串字节本身：`signature = Ed25519.sign(私钥, payload_bytes)`。正文字段顺序、空格不限，软件不做规范化，验的就是收到的字节。
- `kid`：签名所用密钥的编号（可选，用于以后换密钥）。软件会用内置的所有公钥逐个尝试。
- base64url：RFC 4648 §5 的 URL 安全字母表（`-` `_`），**去掉末尾的 `=`**。

正文字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `v` | int | 格式版本，目前为 `1` |
| `license_id` | string | 授权编号，如 `lic_7Q2M9K` |
| `holder` | string | 显示给用户看的持有人：名字或**打码邮箱**（`z***@gmail.com`），不要放完整邮箱和手机号（文件会存在用户电脑上） |
| `tier` | string | `personal` / `commercial` / `oem` |
| `features` | string[] | 解锁的功能，目前只有 `"no-watermark"` |
| `issued_at` | string | 签发时间，ISO 8601 带时区（`2026-12-22T08:00:00Z`） |
| `expires_at` | string \| null | 到期时间；`null` = 永久 |
| `max_major` | int \| null | 适用的最大大版本号（买 1.x 填 `1`）；`null` = 不限 |
| `machine` | string \| null | 绑定的设备指纹（见第 4 节）；`null` = 不绑设备（只在后台手工签发离线文件时使用） |

软件的判断顺序：签名无效 → `invalid`；`machine` 不是本机 → `other_machine`；当前大版本 > `max_major` → `old_version`；已过 `expires_at` → `expired`；否则 `valid`，含 `no-watermark` 就允许关水印。

## 3. 密钥

- 生成（由用户在可信的电脑上做，**私钥不经过聊天、邮件或代码仓库**）：
  ```sh
  openssl genpkey -algorithm ed25519 -out kutoon-license-k1.pem
  # 给软件的公钥（原始 32 字节的 base64）：
  openssl pkey -in kutoon-license-k1.pem -pubout -outform DER | tail -c 32 | base64
  ```
- 私钥放 Nacos 生产 namespace（或 K8s Secret 注入环境变量）。Java 21 自带 Ed25519：`KeyFactory.getInstance("Ed25519")` 读 PKCS#8，`Signature.getInstance("Ed25519")` 签名。
- 公钥交给软件端，写进 `license.py` 的 `PUBLIC_KEYS`，随版本发布。换密钥时：新密钥 `k2` 先随新版软件发布（`PUBLIC_KEYS` 同时含 k1、k2），服务器再切到 k2 签名。

## 4. 设备指纹

软件计算后原样上传，服务器当作不透明字符串（32 位小写十六进制）：

```
machine = sha256("kutoon:" + 系统机器号).hexdigest()[:32]
```

macOS 取 `IOPlatformUUID`，Windows 取注册表 `HKLM\SOFTWARE\Microsoft\Cryptography\MachineGuid`。重装系统会变，需要用户先释放旧设备，或由后台释放。

## 5. 授权码

- 格式：`KUTOON-XXXX-XXXX-XXXX`，`X` 取 Crockford Base32（不含 I L O U），12 位随机 ≈ 60 bit。
- 比较前规范化：去空格，转大写，`O→0`、`I/L→1`。
- 库里只存规范化后的 SHA-256 和末 4 位（后台展示用），不存明文；生成时只显示一次，给售卖人员发给买家。

## 6. 客户端接口（不需要登录）

基址 `https://www.kutoon.com`，路径 `/api/kutoonlicense/...`，由网站（web）转发到 console 的 `/app/kutoonlicense/...`（网关的公开域名要求 App 的加密协议，桌面软件不走网关）。POST，`Content-Type: application/json`。三个接口的请求都带：

| 字段 | 说明 |
|---|---|
| `machine` | 设备指纹（第 4 节） |
| `app_version` | 软件版本，如 `1.2.0` |
| `platform` | `darwin` / `win32` |

**响应外壳**：console 的约定 `{"result": "success", "code": 0, "msg": null, "model": {...}}`；失败时 `result` 为 `"fail"`，`code` 用下表的错误码，`msg` 写**给用户看的中文**（软件原样显示）。HTTP 状态码 200 或 4xx 都可以，软件两种都认。

### 6.1 激活 `POST /api/kutoonlicense/activate`

请求：`{"code": "KUTOON-…", "machine": "…", "app_version": "…", "platform": "…"}`

成功：`{"result": "success", "code": 0, "msg": null, "model": {"license": "<授权文件全文>"}}`，`machine` 字段写入本机指纹。

规则：
- 授权码存在且有效；同一设备重复激活**幂等**（返回新签的文件，不多占名额）。
- 已占名额数 < `max_machines` 才能激活新设备；个人版 `max_machines = 1`。
- 订阅已到期：仍然返回文件（软件显示「已到期」），方便用户续费后刷新。
- `max_major` 写授权买的大版本；`app_version` 的大版本更高时照常返回（软件显示「版本不符」）。

### 6.2 刷新 `POST /api/kutoonlicense/refresh`

请求：`{"license": "<当前授权文件全文>", "machine", "app_version", "platform"}`

服务器先验签（必须是我们签的），取出 `license_id`，查库返回**当前最新**的授权（续期后的 `expires_at`、升级后的 `max_major`、吊销状态），重新签发。设备必须是该授权已登记的设备。

### 6.3 释放 `POST /api/kutoonlicense/deactivate`

请求：`{"license": "<当前授权文件全文>", "machine", "app_version", "platform"}`

验签后释放该设备的名额，成功返回 `{"result": "success", "code": 0, "msg": null, "model": {}}`。软件随后删除本机的授权文件。建议限制释放频率（如每个授权 30 天内最多 3 次），防止一码多人轮流用。

### 错误码（`code`，`msg` 举例）

| code | 含义 | msg 举例 |
|---|---|---|
| 40001 | 参数错误 | 请求参数不完整 |
| 40401 | 授权码不存在 | 授权码不存在，请检查是否输错 |
| 40301 | 授权已吊销 | 这个授权已被停用，请联系我们 |
| 40901 | 名额已满 | 这个授权已经激活在另一台电脑上，请先在那台电脑上释放 |
| 40902 | 释放过于频繁 | 30 天内释放次数已用完，请联系我们 |
| 40101 | 授权文件签名无效 | 授权文件无效 |
| 40402 | 设备未登记 | 这台电脑没有激活过这个授权 |
| 42901 | 请求太频繁 | 尝试次数太多，请稍后再试 |

## 7. 限流

- 激活接口：同一 IP 每分钟 10 次、每天 100 次；同一授权码每小时 20 次（Redis 计数）。
- Cloudflare 再加一条针对 `/api/kutoonlicense/*` 的速率规则。
- 失败的授权码尝试记日志，便于发现撞库。

## 8. 吊销

已离线使用的授权文件无法远程作废：吊销只在用户下次「刷新」时生效（刷新返回 40301，软件保留旧文件但提示）。永久授权很少刷新，所以**吊销主要靠不再续期**。这是离线验证的代价，接受。

## 9. 后台（fav_admin，接口 `/admin/kutoonlicense/...`）

- 生成授权码：填持有人显示名、联系邮箱（只存库，不进文件）、档位、台数、到期日（可空）、大版本、备注；可选关联 `customer_id`；批量生成。
- 直接签发离线授权文件（可选绑定设备指纹）。
- 列表与详情：状态、已激活设备（指纹前 8 位、平台、版本、激活时间、最近刷新）、操作日志。
- 操作：释放某台设备、吊销 / 恢复、修改到期日和大版本（用户刷新后生效）。

## 10. 表结构建议（以 console 的设计为准）

- `kutoon_license`：`id`, `license_id`, `code_hash`, `code_last4`, `holder`（显示名）, `email`, `customer_id`（可空）, `tier`, `features`（JSON）, `max_machines`, `issued_at`, `expires_at`（可空）, `max_major`（可空）, `status`（active / revoked）, `note`, `created_by`, `created_at`, `updated_at`
- `kutoon_license_device`：`id`, `license_id`, `machine`, `platform`, `app_version`, `activated_at`, `last_refresh_at`, `released_at`（可空，释放后保留记录）
- `kutoon_license_log`：`id`, `license_id`, `action`（activate / refresh / deactivate / revoke / admin_release …）, `machine`, `ip`, `result`, `created_at`

## 11. 联调

- 软件端可以临时信任测试公钥：启动引擎前设置环境变量 `KUTOON_LICENSE_KEYS=<base64 公钥>`（多个用逗号分隔），`KUTOON_LICENSE_SERVER=<测试服务器地址>`。
- 服务器签出的文件可以直接在软件「设置 → 授权 → 导入授权文件」里验证；签名格式不对会提示「签名无效」。
