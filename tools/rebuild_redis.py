"""Redis 重建 / 对账命令行工具。

用法：
    python tools/rebuild_redis.py            # 从 MySQL 重建 Redis 热区
    python tools/rebuild_redis.py --flush    # 先清空 Redis 再重建（演示 N4）
    python tools/rebuild_redis.py --reconcile# 只做两库对账
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.services import rebuild_service


def main():
    """解析命令行参数：重建（可选先清空）或只对账。"""
    parser = argparse.ArgumentParser(description="Redis 重建与两库对账")
    parser.add_argument("--flush", action="store_true", help="重建前清空 Redis")
    parser.add_argument("--reconcile", action="store_true", help="只输出对账结果")
    args = parser.parse_args()

    # 只对账：不修改 Redis，适合排查问题
    if args.reconcile:
        print(json.dumps(rebuild_service.reconcile(), ensure_ascii=False, indent=2))
        return 0

    # 重建后立即对账，差异为 0 才返回成功退出码
    info = rebuild_service.rebuild_redis(reset=args.flush)
    print("重建完成：", json.dumps(info, ensure_ascii=False))
    report = rebuild_service.reconcile()
    print("对账结果：", json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
