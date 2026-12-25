# 安全边界与漏洞报告 / Security

只连接可信本机客户端。默认只读策略限制请求参数，不能隔离已授权的第三方原生代码——原生插件在 DSH 进程内执行任意代码，桥接不提供进程沙箱。不要把发布目录、项目文件或模型生成的路径视为可信执行入口。执行前核对 Node、DSH、插件和策略来源。使用 apiKeyEnv 引用凭据。价格表只能放模型标识和数字，不要存放 API 密钥。发现异常先停止新任务，核对已有作业并撤销有问题的配置，确认副作用后再恢复。

## 报告漏洞 / Reporting vulnerabilities

请通过 GitHub Security Advisories 私下提交安全报告：<https://github.com/xfx262866551/dsh-mcp/security/advisories/new>（也可从仓库的 [Security 页面](https://github.com/xfx262866551/dsh-mcp/security) 进入 Report a vulnerability）。请勿在公开 Issue 中披露未修复的漏洞细节。当前处于公开预览阶段，主要支持最新候选版本（2.1.0rc8）。

Report suspected vulnerabilities privately through GitHub Security Advisories at https://github.com/xfx262866551/dsh-mcp/security/advisories/new. Send a minimal synthetic reproduction, affected version (2.1.0rc8 preview or later) and expected outcome. Never post private configuration, credentials or raw logs in public issues. Do not retry uncertain writes automatically. File allowlists and pattern checks require manual review. Native plugin processes are not sandboxed by the bridge.
