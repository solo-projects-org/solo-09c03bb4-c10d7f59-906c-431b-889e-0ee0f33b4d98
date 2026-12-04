"""路温集合预报排名区间核验服务。

模块划分：
- ``verify``: 纯函数——排名区间与等宽桶重叠分配（不接触数据库）。
- ``db``: SQLite 连接、schema 与事务上下文。
- ``repositories``: 原始表（预报/实测）与派生读模型（rank_segments）。
- ``services``: 用例编排，保证批次事务与增量重建。
- ``routers`` / ``schemas``: FastAPI 接口与请求响应模型。
- ``seed``: 确定性的扩容前后演示数据。
"""

__version__ = "1.0.0"
