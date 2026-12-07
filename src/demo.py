"""离线演示数据：未配置模型 Key 时，也能完整走通界面与交互。

数据与 data/knowledge 下的样例一致，用于答辩/面试现场的零依赖演示。
"""

from datetime import datetime


def demo_outcome() -> dict:
    """返回一份符合 DiagnosisResult 契约的演示诊断结果。"""
    return {
        "diagnosis": {
            "fault_type": "机械",
            "possible_causes": [
                "3 号关节 RV 减速器齿轮磨损（周期性与负载相关，最符合描述）",
                "关节轴承润滑不足或润滑脂老化，导致摩擦异响",
                "减速器背隙增大，重载时冲击噪声加剧",
            ],
            "confidence": 0.82,
            "repair_steps": [
                "停机并执行上锁挂牌（LOTO），确认伺服下电",
                "手动盘车感受 3 号关节阻力与异响位置，排除卡滞",
                "拆检 3 号关节减速器，测量背隙并与出厂基准对比",
                "确认磨损后更换 RV 减速器，按力矩表复紧法兰螺栓",
                "更换后执行零点标定，低速空运行 30 分钟验证异响是否消除",
            ],
            "evidence": [
                {
                    "quote": "关节运行异响，周期性噪声，重载时加剧；可能原因：减速器齿轮磨损、"
                             "轴承损伤或润滑不足、联轴器松动。",
                    "source_doc": "fault_codes.json",
                    "page": None,
                },
                {
                    "quote": "3 号关节周期性异响，重载时明显加剧，无报警码 → 实际原因："
                             "3 号关节减速器齿轮磨损 → 更换 RV 减速器并零点标定，异响消除。",
                    "source_doc": "work_orders.json",
                    "page": None,
                },
                {
                    "quote": "能复现的故障优先排查；间歇性故障先查线缆与接头。"
                             "更换编码器相关部件后必须零点校验。",
                    "source_doc": "maintenance_manual_sample.md",
                    "page": 1,
                },
            ],
            "need_human": False,
            "spare_parts": "RV减速器、润滑脂（依据同类历史工单）",
            "notes": "演示数据：真实使用时结论由模型基于检索资料生成，并强制引用溯源。",
        },
        "tool_trace": [
            "query_fault_code(E1003)",
            "search_manual(fault_description)",
            "query_work_orders(fault_description)",
            "query_spare_parts(机械)",
        ],
    }


def demo_meta() -> dict:
    now = datetime.now()
    return {
        "report_id": f"DX-DEMO-{now:%H%M%S}",
        "time": now.strftime("%Y-%m-%d %H:%M"),
        "robot_model": "generic-six-axis",
        "elapsed": 2.4,
        "fault": "3 号关节运行时异响，重载时加剧，无报警码（演示样例）",
        "is_demo": True,
    }
