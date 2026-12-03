# 数据结构（`data/`）

全部 UTF-8 JSON，无外部数据库。下面字段是**从本机真实数据反推**（2026-11-30 快照），不是设计稿。

---

## `services.json` —— 服务登记主库（顶层是**数组**）

实测 357 条。单条字段：

| 字段 | 说明 |
|---|---|
| `id` | `svc-xxxxxxxx` |
| `name` / `ip` / `port` | 显示名、监听地址、端口 |
| `health_url` | 健康检查 URL，空 = 未配置（只能证明端口在听） |
| `kind` | `monitor_only` / `managed` 等 |
| `start_mode` / `start_exe` / `start_args` / `start_cwd` | 启动方式（`none` / `exe` / `task` / `service`） |
| `task_name` / `service_name` | 计划任务名 / Windows 服务名 |
| `start_url` / `web_url` | 快速访问用 |
| `stop_mode` / `stop_exe` / `stop_args` / `stop_cwd` | 停止方式 |
| `log_path` | 日志文件 |
| `interval` | 监控间隔（秒） |
| `enabled` / `auto_recover` / `expect_running` / `pinned` | 行为开关 |
| `tags[]` / `notes` | 标签、人工备注（备注里常含工作目录） |
| `created_at` / `updated_at` | 时间戳字符串 |

## `domains.json` —— 域名台账

```jsonc
{ "version": 1, "updated_at": "…", "domains": [ {
    "id", "host", "root_domain", "subdomain", "url_path",
    "purpose", "description", "project_id", "project_name",
    "service_id", "service_name", "port", "link_type", "upstream",
    "access_type", "source", "evidence", "confidence", "manual",
    "dns_ok", "dns_ips", "tls_ok", "public_ok", "http_status",
    "biz_ok", "biz_note", "last_checked_at", "created_at", "updated_at",
    "history"
} ] }
```

`dns_ok` / `tls_ok` / `public_ok` / `biz_ok` 是四个不同层级的探测结论 —— 分开存是为了
「本机写库成功」不被误当成「公网可用」。

## `端口占用台账.json` —— 按端口号为键

```jsonc
{ "21": { "port": 21, "project": "FileZilla Server（FTP 主口）",
  "category": "系统工具", "owner_path": "C:\\Windows\\system32",
  "entry": "", "status": "listening", "listening": true,
  "process": "FileZilla Server.exe", "launcher": "", "managed": false,
  "locked": false, "first_seen": "…", "seen_by_runs": 34, "note": "",
  "updated": "…" } }
```

## `discovered_meta.json` —— 自动发现端口的补充信息（按端口号为键）

```jsonc
{ "21": { "title": "", "exe": "E:\\phpstudy_pro\\…\\FileZilla Server.exe", "ts": 1792577520.37 } }
```

## `settings.json` / `runtime.json` —— 用户设置与运行态

字段一致：`monitor_enabled` `interval_seconds` `show_system_ports` `tray_notify`
`confirm_dangerous` `start_wait_seconds` `stop_wait_seconds` `http_timeout`
`auto_recover_limit_per_hour` `window_geometry`。
`runtime.json` 可删，重启自建。

## `ports_reserved.json`

```jsonc
{ "reserved": [8899, 9121] }
```

## `data/assets/assets.json` —— 资产台账

```jsonc
{ "meta": { "migrated_at": "…", "origin": "101:8090 资产管理器",
            "origin_registry": "资产登记.json", "last_scan": "…",
            "last_health_check": "…", "total": 265, "docs": 478 },
  "assets": [ { "id", "name", "cn_name", "category", "host", "path",
                "status", "health", "backup", "update", "auto_start",
                "tags", "desc", "depends_on", "depended_by",
                "created", "updated", "checked", "source", "version", "doc" } ] }
```

实测 265 条资产、478 份文档快照（`docs/`，**已做凭据脱敏**）。

## `data/assets/` 其它

| 文件 | 作用 |
|---|---|
| `svc_map.json` | 服务 → 资产/项目的映射缓存 |
| `pathstate.json` | 路径存在性判定缓存（「这条路径在本机是不是真的在」） |
| `docs/*.md` | 各资产的历史说明文档快照 |

## `data/selftest-*.txt`

自检的输出与源码片段，用于排障，不是运行必需。
