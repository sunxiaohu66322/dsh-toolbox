# 局域网 SSH 无密码互连配置

**配置时间**: 2026-06-05  
**配置机器**: 101 (Linux), 102 (Windows), 103 (Windows)  
**中心节点**: 101 (Linux) — 所有远程控制从 101 发起

---

## 三台机器 SSH 状态总览

| 机器 | 主机名 | IP | 系统 | 用户名 | SSH状态 | 连接命令 |
|------|--------|-----|------|--------|---------|----------|
| **101** | no1-machine | 192.168.0.101 | Linux | simon | ✅ 密钥认证 | `ssh simon@192.168.0.101` |
| **102** | DESKTOP-0T79NOJ | 192.168.0.102 | Windows | Administrator | ✅ 密钥认证 | `ssh Administrator@192.168.0.102` |
| **103** | (待确认) | 192.168.0.103 | Windows | Administrator | ✅ 密钥认证 | `ssh Administrator@192.168.0.103` |

---

## 101 (Linux) — 中心控制节点

**角色**: 所有远程 SSH 命令的发起端

### SSH 配置
```
~/.ssh/id_ed25519          # 私钥
~/.ssh/id_ed25519.pub      # 公钥 (用于分发到 102/103)
~/.ssh/config              # 主机别名配置
```

### 公钥指纹
```
ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOJEiXUtz0J+RSRT//9lNVtIFffjPaWwOZ2B10sLV/ju court-rescue-1774452406
```

### config 配置
```
Host 3号机 192.168.0.103
    HostName 192.168.0.103
    User Administrator
    IdentityFile ~/.ssh/id_ed25519
    IdentityFile ~/.ssh/id_ed25519_simon
    IdentitiesOnly yes
    PubkeyAuthentication yes
    PreferredAuthentications publickey
    ControlMaster auto
    ControlPath ~/.ssh/sockets/%r@%h-%p
    ControlPersist 600

Host 192.168.0.107
    HostName 192.168.0.107
    User Administrator
    IdentityFile ~/.ssh/id_ed25519
    IdentityFile ~/.ssh/id_ed25519_simon
    IdentitiesOnly yes
    PubkeyAuthentication yes
    PreferredAuthentications publickey
    ControlMaster auto
    ControlPath ~/.ssh/sockets/%r@%h-%p
    ControlPersist 600

Host *
    ServerAliveInterval 15
    ServerAliveCountMax 4
    TCPKeepAlive yes
    ConnectionAttempts 3
```

---

## 102 (Windows) — 辅助机

**主机名**: DESKTOP-0T79NOJ  
**IP**: 192.168.0.102  
**用户名**: Administrator

### SSH 配置步骤
1. 安装 OpenSSH 服务器
2. 启动 sshd 服务并设置自动启动
3. 防火墙放行 22 端口
4. 配置密钥认证（使用 101 的公钥）

### 密钥存储位置
```
C:\ProgramData\ssh\administrators_authorized_keys
```

### 验证命令
```bash
ssh Administrator@192.168.0.102 "whoami"
# 输出: desktop-0t79noj\administrator
```

---

## 103 (Windows) — 辅助机

**IP**: 192.168.0.103  
**用户名**: Administrator

### SSH 配置步骤
同 102，密钥存储在：
```
C:\Users\Administrator\.ssh\authorized_keys
```

### 验证命令
```bash
ssh Administrator@192.168.0.103 "whoami"
```

---

## 快速连接命令

```bash
# 连接 101 (本机)
ssh simon@192.168.0.101

# 连接 102
ssh Administrator@192.168.0.102

# 连接 103
ssh Administrator@192.168.0.103

# 或使用别名
ssh 3号机
```

---

## 故障排查

| 问题 | 原因 | 解决 |
|------|------|------|
| Permission denied | 密钥未配置或权限错误 | 检查 authorized_keys 文件内容和权限 |
| No route to host | 防火墙或 SSH 服务未启动 | 检查防火墙状态和 sshd 服务 |
| 用户名错误 | config 中 User 配置错误 | 修正 ~/.ssh/config 中的 User 字段 |

---

## 资产登记

- **A1736**: 鸿蒙2号SSH远程控制 (192.168.0.102)
- **A1737**: 鸿蒙3号SSH远程控制 (192.168.0.103)
