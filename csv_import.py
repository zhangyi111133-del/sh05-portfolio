# -*- coding: utf-8 -*-
"""
CSV / Excel 持仓导入 —— 解析层（csv_import.py）

职责：把用户上传的表格文件（.csv / .xlsx / .xls）解析成程序内部统一的持仓结构
      [{"code": str, "quantity": float, "target_weight": float}, ...]

设计说明：
- 列名宽容匹配：code / 代码 / ticker / symbol 等别名都能识别（见 ALIASES）
- 编码自动探测：优先 UTF-8(含 BOM)，失败再试 GBK（券商/Excel 导出的中文 CSV 多为 GBK）
- 全表按字符串读取，再逐行显式转换，避免 pandas 把 "12" 猜成数字时丢失精度或产生 NaN
- 校验分级：错误行不导入（不入组合），提示行仅提醒（如目标占比合计 ≠ 100%）
- 本模块不依赖 Streamlit，可独立单元测试（与 storage.py 保持同样的设计约定）
"""
import csv
import io
import re

import pandas as pd

# ===================== 模板 =====================
TEMPLATE_FILENAME = "holdings_template.csv"
EXPORT_FILENAME = "holdings_export.csv"
# 模板只给表头，避免用户忘记删除示例行后被误导入假数据
# cost is optional: fill it in to use your real purchase price,
# leave it empty to estimate from the latest price at import time
TEMPLATE_HEADER_LINE = "code,quantity,target_weight,cost"
TEMPLATE_SAMPLE = [
    ("QQQ", "12", "25", "480.50"),
    ("VOO", "8", "35", "610.20"),
    ("NVDA", "20", "15", ""),          # empty cost = estimate from the latest price
]

# ===================== 列名别名 =====================
# 键 = 内部标准列名，值 = 可接受的表头写法（比较时统一小写、去空格）
ALIASES = {
    "code": ["code", "ticker", "symbol", "代码", "股票代码", "证券代码", "标的代码", "股票"],
    "quantity": ["quantity", "qty", "shares", "数量", "持仓数量", "股数", "持股数量", "持仓"],
    "target_weight": ["target_weight", "target", "weight", "占比", "目标占比",
                      "目标配置占比", "目标权重", "配置比例", "权重", "目标配置"],
    "name": ["name", "名称", "股票名称", "证券名称", "标的名称"],
    # optional: when filled in it is used as the real cost basis,
    # when empty the latest available price at import time is used
    "cost": ["cost", "cost_price", "avg_cost", "average_cost", "price", "price_paid",
             "成本价", "成本", "买入价", "买入价格", "成交价", "持仓成本", "持仓成本价"],
}
REQUIRED_COLUMNS = ["code", "quantity", "target_weight"]

# 股票代码允许：字母开头，可含数字、点、横线（覆盖 BRK.B / BF-B 这类写法）
CODE_PATTERN = re.compile(r"^[A-Z][A-Z0-9.\-]{0,9}$")


class ImportError(Exception):
    """导入失败（文件无法解析 / 缺少必需列）。"""


def build_template_bytes(with_sample: bool = False) -> bytes:
    """生成 CSV 模板字节流（默认仅表头）。"""
    lines = [TEMPLATE_HEADER_LINE]
    if with_sample:
        lines += [",".join(row) for row in TEMPLATE_SAMPLE]
    return ("\n".join(lines) + "\n").encode("utf-8-sig")


def _fmt_number(value) -> str:
    """数值转字符串：整数不带小数点，小数去掉末尾多余的 0。"""
    try:
        num = float(value)
    except (TypeError, ValueError):
        return ""
    if abs(num - round(num)) < 1e-9:
        return str(int(round(num)))
    return f"{num:.4f}".rstrip("0").rstrip(".")


def build_export_bytes(holdings, names=None, costs=None) -> bytes:
    """把当前组合导出成 CSV（与导入模板同一套列，可改完再导回）。

    holdings: [{"code", "quantity", "target_weight"}]
    names: {code: 名称}；有名称时额外加一列 name（导入时该列会被忽略，只为在 Excel 里好读）
    costs: {code: current cost basis}; when given, a cost column is added so a
           round trip keeps the cost basis instead of re-estimating it
    """
    names = names or {}
    costs = costs or {}
    valid_costs = {str(k or "").upper(): float(v) for k, v in costs.items()
                   if v and float(v) > 0}
    use_name = any(str(names.get(h.get("code", "")) or "").strip() for h in holdings)
    use_cost = any(valid_costs.get(str(h.get("code", "")).upper()) for h in holdings)

    header = ["code", "quantity", "target_weight"]
    if use_cost:
        header.append("cost")
    if use_name:
        header.append("name")
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(header)
    for h in holdings:
        code = str(h.get("code", ""))
        row = [code, _fmt_number(h.get("quantity")),
               _fmt_number(h.get("target_weight"))]
        if use_cost:
            row.append(_fmt_number(valid_costs.get(code.upper())))
        if use_name:
            row.append(str(names.get(h.get("code", "")) or "").strip())
        writer.writerow(row)
    return buf.getvalue().encode("utf-8-sig")


def read_table(data: bytes, filename: str) -> tuple:
    """把上传的文件读成 DataFrame（全部列为字符串）。

    返回 (df, 说明文字)。说明文字用于界面提示（用了哪种编码 / 读了哪种格式）。
    解析失败抛 ImportError，文案面向用户可直接展示。
    """
    suffix = (filename or "").lower().rsplit(".", 1)[-1]

    if suffix in ("xlsx", "xls"):
        try:
            df = pd.read_excel(io.BytesIO(data), dtype=str)
        except Exception as exc:
            raise ImportError(f"Could not read the Excel file: {exc}") from exc
        return df, f"Excel file read ({len(df)} rows)"

    # CSV：逐个编码尝试，UTF-8 优先（含 BOM），再试 GBK
    last_err = None
    for enc in ("utf-8-sig", "utf-8", "gbk", "gb18030"):
        try:
            df = pd.read_csv(io.BytesIO(data), dtype=str, encoding=enc)
            return df, f"CSV file read (encoding {enc}, {len(df)} rows)"
        except UnicodeDecodeError as exc:
            last_err = exc
            continue
        except pd.errors.EmptyDataError as exc:
            raise ImportError("The file is empty.") from exc
        except pd.errors.ParserError as exc:
            raise ImportError(f"Could not parse the CSV (check that it is a comma-separated table): {exc}") from exc
        except Exception as exc:
            raise ImportError(f"CSV read failed: {exc}") from exc
    raise ImportError(
        "Could not detect the file encoding (UTF-8 and GBK were tried). "
        "In Excel, use Save As → CSV UTF-8 (comma separated) and retry."
    ) from last_err


def normalize_columns(df: pd.DataFrame) -> pd.DataFrame:
    """把各种写法的表头统一成 code / quantity / target_weight / name。

    缺少必需列时抛 ImportError；无法识别的列原样保留但不参与导入。
    """
    rename = {}
    for col in df.columns:
        key = str(col).strip().lower().replace(" ", "").replace("（", "(").replace("）", ")")
        # 去掉“单位”后缀：如 “目标占比(%)”、“数量(股)”
        key = re.sub(r"\(.*?\)", "", key)
        for canon, aliases in ALIASES.items():
            if key in aliases and canon not in rename.values():
                rename[col] = canon
                break

    df = df.rename(columns=rename)

    missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if missing:
        raise ImportError(
            "Missing required columns: " + ", ".join(missing)
            + f". The header must contain: {' / '.join(REQUIRED_COLUMNS)}"
            + " (legacy Chinese headers are also accepted)."
        )
    return df


def _to_number(value) -> float | None:
    """把单元格转成数字；空值 / 非数字返回 None。

    兼容 “$1,234”、“25%”、“25 %” 这类券商导出常见的写法。
    """
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in ("nan", "none", "-", "—", ""):
        return None
    text = text.replace(",", "").replace("$", "").replace("＄", "")
    is_percent = text.endswith("%")
    text = text.replace("%", "").strip()
    try:
        num = float(text)
    except ValueError:
        return None
    return num


def validate(df: pd.DataFrame, known_codes=None) -> pd.DataFrame:
    """逐行校验并返回带 _status / _note 的预览表。

    known_codes: 行情接口确认存在的代码集合；为 None 时跳过该项校验（网络不可用时）。
    状态取值：OK（可导入）/ WARN（可导入但有问题需注意）/ ERR（不导入）。
    """
    known = set(known_codes) if known_codes else None
    seen = {}
    rows = []

    for idx, row in df.iterrows():
        code_raw = row.get("code")
        code = str(code_raw).strip().upper() if code_raw is not None else ""
        name = str(row.get("name") or "").strip()
        qty = _to_number(row.get("quantity"))
        weight = _to_number(row.get("target_weight"))
        cost = _to_number(row.get("cost"))

        status, notes = "OK", []

        if not code or code.lower() == "nan":
            status, code = "ERR", ""
            notes.append("Ticker is empty")
        elif not CODE_PATTERN.match(code):
            status = "ERR"
            notes.append(f"Ticker '{code}' has an invalid format")

        if qty is None:
            status = "ERR"
            notes.append("Quantity is not a number")
        elif qty <= 0:
            status = "ERR"
            notes.append("Quantity must be greater than 0")

        if weight is None:
            status = "ERR"
            notes.append("Target weight is not a number")
        elif weight <= 0 or weight > 100:
            status = "ERR"
            notes.append("Target weight must be between 0 and 100 (25 means 25%)")

        # cost is optional: empty → estimated from the latest price; a non-positive
        # or non-numeric value is ignored with a warning instead of blocking the row
        if cost is not None and cost <= 0:
            cost = None
            if status != "ERR":
                status = "WARN"
            notes.append("Cost is not a positive number, ignored (estimated from the latest price)")
        elif cost is not None:
            cost = round(float(cost), 4)

        if code:
            if code in seen:
                if status != "ERR":
                    status = "WARN"
                notes.append(f"Duplicate of row {seen[code] + 2}; only the first occurrence is kept")
            else:
                seen[code] = idx

        if known is not None and code and code not in known and status != "ERR":
            status = "ERR"
            notes.append(f"Ticker {code} was not found in the quote feed; check the spelling")

        rows.append({
            "code": code,
            "name": name,
            "quantity": qty,
            "target_weight": weight,
            "cost": cost,
            "_status": status,
            "_note": "; ".join(notes),
        })

    return pd.DataFrame(rows)


def build_portfolio(validated: pd.DataFrame) -> tuple:
    """从校验结果里取出可导入的行。

    返回 (holdings, skipped)：holdings 为内部标准结构（重复代码只保留首次出现）；
    skipped 为被跳过的行数（ERR / 重复）。
    holdings may carry "cost" (a real purchase price the user typed in);
    the caller decides how to use it when creating the opening trades.
    """
    holdings, skipped, kept = [], 0, set()
    for _, row in validated.iterrows():
        if row["_status"] == "ERR":
            skipped += 1
            continue
        code = row["code"]
        if code in kept:
            skipped += 1
            continue
        kept.add(code)
        item = {
            "code": code,
            "quantity": float(row["quantity"]),
            "target_weight": float(row["target_weight"]),
        }
        cost = row.get("cost")
        if cost is not None and not pd.isna(cost) and float(cost) > 0:
            item["cost"] = float(cost)
        holdings.append(item)
    return holdings, skipped


def weight_sum(holdings) -> float:
    """目标占比合计（用于提示是否等于 100%）。"""
    return round(sum(h.get("target_weight", 0) for h in holdings), 2)
