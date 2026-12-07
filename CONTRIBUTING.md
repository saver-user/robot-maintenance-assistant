# 参与贡献

请先提交可复现的问题、预期行为与脱敏样例。开发使用 Python 3.12；安装 requirements.txt、pytest、ruff，可选安装 requirements-vision.txt。

提交前运行 pytest -o addopts= 和 npm ci 后 node --test tests/browser/*.test.cjs。模型权重不入库；真实相机、实机 PLC 和模型接口需要独立验收。修改修复工具必须增加越权、过期版本、回读失败与回滚测试。

不得提交 API 密钥、客户手册、真实工单、现场照片、运行数据库、模型权重或未经授权的数据。示例资料必须标注合成来源。新依赖请附许可证来源及用途。贡献采用仓库 LICENSE；提交者需有权提供相关代码。
