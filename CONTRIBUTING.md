# 贡献与验证 / Contributing

感谢参与 DSH MCP 贡献！问题反馈与功能建议请提交至 [GitHub Issues](https://github.com/xfx262866551/dsh-mcp/issues)，代码改动请提交 Pull Request。所有贡献均以 [MIT License](LICENSE) 授权（Copyright (c) 2026 xfx262866551）。

使用独立 Windows Python 3.12 环境，安装项目及 setuptools（>=77）、wheel。先在临时目录复现并新增回归测试。示例使用虚构标识、回环模型和临时 DSH_HOME。提交前检查日志、路径、配置及依赖来源。禁止提交私人会话、密钥、真实本机用户路径或原生二进制。

Contributions are welcome via GitHub Issues and Pull Requests at https://github.com/xfx262866551/dsh-mcp and are licensed under the MIT License. Run from the source root in a clean Python 3.12 environment on Windows with setuptools>=77. Use synthetic fixtures only and document permission changes, failure cases and rollback. Do not submit credentials, personal local paths or session data. By submitting a contribution, you agree that it is released under the MIT License.

```powershell
python -m pip install "setuptools>=77" wheel .
python -m unittest discover -s tests
python -m ops.m4_compare
python -m ops.release dist/candidate
```

Use a fresh destination for every build. Install the generated wheel in a separate venv, run pip check, then run python -m ops.installed_smoke with the path to that environment’s python.exe. Confirm both tool counts and both offline jobs. Inspect the release file list before considering publication. See [CHANGELOG.md](CHANGELOG.md) for release history.
