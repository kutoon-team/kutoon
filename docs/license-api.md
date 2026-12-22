# 咕咚汉化授权：机器码与授权码

完全离线（用户决定，2026-12-22）：软件显示本机的**机器码**；用户把机器码发给我们；我们在后台录入机器码和授权条款（有效期固定写在码里），用私钥算出**授权码**发给用户；用户把授权码粘贴进软件，软件用内置公钥离线验证。软件不连任何授权服务器。

软件端实现：`engine/src/kutoon_engine/license.py`（验证）、`license_tool.py`（我们这边的参考实现：生成密钥、算授权码）。

## 1. 原则

- 软件的所有功能都不需要授权；授权只用来去掉导出图片上的「咕咚汉化」水印。
- 一个授权码只对一台电脑（一个机器码）有效。换电脑、到期续期、升级大版本：用户发来新的机器码，我们重新算一个授权码。
- 授权码带 Ed25519 签名，只有持有私钥的我们能算出来；改动任何一位都会验证失败。
- 已发出的授权码无法远程作废，所以靠有效期控制：订阅填到期日，到期后软件恢复水印。

## 2. 机器码

```
machine_id   = sha256("kutoon:" + 系统机器号) 的十六进制
machine      = machine_id 的前 10 字节
机器码        = Crockford Base32(machine)，16 个字符，每 4 个一组用 - 连接，如 8VVV-NFTB-9TYY-810Q
```

系统机器号：macOS 取 `IOPlatformUUID`，Windows 取注册表 `HKLM\SOFTWARE\Microsoft\Cryptography\MachineGuid`。重装系统后可能变化，用户重新发机器码即可。

## 3. 授权码（第 1 版）

22 字节正文 + 64 字节 Ed25519 签名，共 86 字节；整体做 Crockford Base32（138 个字符），每 5 个一组用 `-` 连接。

| 偏移 | 字段 | 字节 | 说明 |
|---|---|---|---|
| 0 | version | 1 | 固定 `1` |
| 1–4 | serial | 4 | 授权编号，大端无符号整数（后台自增） |
| 5–14 | machine | 10 | 机器码解码后的 10 字节 |
| 15 | tier | 1 | `1` 个人授权、`2` 团队授权、`3` 集成授权（内部代码，界面上的叫法；授权码全部免费） |
| 16 | features | 1 | 位标志：bit0 = 去水印 |
| 17–18 | issued | 2 | 签发日，自 2026-01-01 起的天数，大端 |
| 19–20 | expires | 2 | **最后有效日**，自 2026-01-01 起的天数，大端；`0` = 长期 |
| 21 | max_major | 1 | 适用的最大大版本号；`255` = 不限 |
| 22–85 | signature | 64 | Ed25519 对第 0–21 字节的签名 |

结构体（Python `struct`）：`>BI10sBBHHB`。

**Crockford Base32**：字母表 `0123456789ABCDEFGHJKMNPQRSTVWXYZ`（不含 I L O U）。把字节串当作一个大端大整数，左移到 5 的倍数位后每 5 位取一个字符（无填充）。解码时忽略 `-`、空格、换行，大小写不敏感，`O→0`、`I/L→1`。

软件验证顺序：签名不对或抄错 → `invalid`；机器码不是本机 → `other_machine`；当前大版本 > max_major → `old_version`；今天 > expires → `expired`；否则 `valid`，含去水印就允许关水印。

## 4. 密钥

```sh
cd engine
.venv/bin/python -m kutoon_engine.license_tool keygen kutoon-license.pem
# 打印 public key: <base64>
```

- 私钥文件由用户保管，放进后台的安全配置（如 Nacos 生产 namespace、K8s Secret），**不经过聊天、邮件或代码仓库**。
- 公钥交给软件端，写进 `license.py` 的 `PUBLIC_KEYS` 随版本发布。换密钥时新旧公钥并存一段时间。
- Java 21 自带 Ed25519：私钥为 PKCS#8 PEM，`KeyFactory.getInstance("Ed25519")` 读取，`Signature.getInstance("Ed25519")` 签名。

## 5. 算授权码

参考实现（可以先用它手工发码）：

```sh
.venv/bin/python -m kutoon_engine.license_tool issue --key kutoon-license.pem \
    --machine 8VVV-NFTB-9TYY-810Q --serial 123 --days 365 [--tier personal] [--major 1]
# 有效期三选一：--days N（含今天共 N 天）、--until 2027-12-31、--forever
```

工具会用对应的公钥自检后再输出。后台实现同样的计算，结果可以和工具互相验证（同一组输入，正文字节必须一致；Ed25519 签名是确定性的，所以授权码也完全一致）。

## 6. 后台（fav_admin + console 的 `/admin/kutoonlicense/...`）

- **签发**：录入机器码（校验格式）、持有人、联系方式、档位、有效期（天数 / 到期日 / 长期）、大版本、备注；可选关联 `customer_id`。保存记录并显示授权码（可复制）。
- **列表**：编号、持有人、机器码、档位、签发日、到期日、备注；按机器码、持有人搜索；可重新显示授权码。
- **续期 / 换机**：基于原记录，填新机器码或新到期日，生成新编号的授权码（原记录保留）。
- 不需要任何面向客户端的公开接口。

表结构建议（以 console 的设计为准）：

- `kutoon_license`：`id`, `serial`（唯一，写进码里）, `machine_code`, `holder`, `contact`, `customer_id`（可空）, `tier`, `features`, `issued_on`, `expires_on`（可空 = 长期）, `max_major`（可空）, `code`（生成的授权码）, `renewed_from`（可空，续期 / 换机的上一条）, `note`, `created_by`, `created_at`

## 7. 联调

软件端临时信任测试公钥：启动引擎前设置 `KUTOON_LICENSE_KEYS=<base64 公钥>`（多个用逗号分隔）。后台算出的授权码粘贴进「设置 → 授权 → 输入授权码」即可验证。
