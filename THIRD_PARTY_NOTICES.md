# 第三方组件与数据

本项目源码选择 AGPL-3.0-only，完整条款见 LICENSE。不得将第三方组件或权重重新声明为本项目原创。

| 组件 | 用途 | 许可证核对入口 |
|---|---|---|
| Ultralytics | 可选 YOLO 本地推理 | 上游仓库 LICENSE；AGPL-3.0 或另行企业授权 |
| PyTorch / torchvision | CPU 推理 | 对应版本发行包 LICENSE |
| FastAPI / Starlette | HTTP 服务 | 对应版本发行包 LICENSE |
| LangChain / LangGraph | 检索、智能体编排 | 对应版本发行包 LICENSE |
| Chroma / rank-bm25 | 可选向量、词法检索 | 对应版本发行包 LICENSE |
| Pillow / pypdf | 图片处理、可选 PDF 依赖 | 对应版本发行包 LICENSE |
| Playwright | 浏览器验收 | 对应版本发行包 LICENSE |

模型权重不随源码发布，使用者须自行从权利方获取并遵循其条款。开发验收使用的 bus 图片不随发布包分发。data/knowledge 为合成示例，不能代替厂家资料。以上为组件用途清单，不是完整 SBOM 或法律意见；发布部署镜像前需针对其实际依赖版本完成完整许可证和漏洞扫描。
