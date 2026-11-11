#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter


DEFAULT_REPORT_OUTPUT_DIR = Path.home() / "Downloads"
MARKET_CLUSTER_OUTSIDE_THRESHOLD = 3

OPS_SHEET_NAMES = ("商户本月累计数据", "商户本月累计")
DAILY_SHEET_NAMES = ("商户当日数据",)

HEADER_ALIASES = {
    "merchant_id": ["商户ID", "商家ID", "merchant_id", "merchantId"],
    "full_name": ["商户全称", "商家全称", "门店全称", "门店名称", "名称", "name"],
    "short_name": ["商户简称", "商家简称", "店铺简称", "简称", "shortName", "short_name"],
    "owner": ["C2负责人", "c2负责人", "所属C2负责人", "负责人", "销售姓名", "商家所属销售姓名", "线上运营负责人", "owner"],
    "status": ["合作状态", "商家状态", "商家合作状态", "状态", "status"],
    "inventory": ["在售车源数", "dcd在售车源量", "在售车源量", "车源数", "库存", "库存数", "inventory", "stock"],
    "avg_price": ["在售车均价", "在售车源均价", "车源均价", "avg_car_price", "avgCarPrice", "average_car_price"],
}


THIN = Side(style="thin", color="D9D9D9")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
HEADER_FILL = PatternFill("solid", fgColor="1F4E78")
HEADER_FONT = Font(color="FFFFFF", bold=True)
CENTER = Alignment(horizontal="center", vertical="center")
LEFT = Alignment(horizontal="left", vertical="center")


@dataclass
class Merchant:
    merchant_id: str
    full_name: str | None
    short_name: str | None
    owner: str | None
    status: str
    cars: int
    avg_price: float | None = None


@dataclass
class SheetSlice:
    source_name: str
    headers: list[str]
    rows: list[list]
    records: dict[str, Merchant]


@dataclass
class MarketCompareGroup:
    group_key: str
    market_id: str
    market_name: str
    district: str
    market_type: str
    outside_summary: bool
    total_count: int
    signed_off_records: list[dict[str, object]]
    retained_records: list[dict[str, object]]
    new_records: list[dict[str, object]]


@dataclass
class MarketCompareSummary:
    groups: list[MarketCompareGroup]
    matched_market_count: int
    retained_count: int
    retained_old_inventory: int
    retained_new_inventory: int
    retained_delta: int
    retained_increased_count: int
    retained_increased_delta: int
    retained_decreased_count: int
    retained_decreased_delta: int
    retained_flat_count: int
    retained_drop_gte3_count: int
    retained_drop_gte3_delta: int
    signed_off_count: int
    signed_off_loss_inventory: int
    new_count: int
    new_old_inventory: int
    new_new_inventory: int
    new_delta: int


def normalize_text(value) -> str:
    return "" if value is None else str(value).strip()


def normalize_header(value) -> str:
    return "".join(normalize_text(value).lower().split())


def normalize_merchant_id(value) -> str:
    text = normalize_text(value)
    if text.endswith(".0") and text[:-2].isdigit():
        return text[:-2]
    return text


def has_value(value) -> bool:
    text = normalize_text(value)
    return text not in {"", "NULL", "null"}


def parse_num(value) -> int:
    if value in (None, ""):
        return 0
    if isinstance(value, (int, float)):
        return int(float(value))
    text = str(value).strip().replace(",", "")
    if not text:
        return 0
    if text.endswith("%"):
        text = text[:-1]
    try:
        return int(float(Decimal(text)))
    except (InvalidOperation, ValueError):
        return 0


def parse_float(value) -> float | None:
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "")
    if not text or text.upper() == "NULL":
        return None
    if text.endswith("%"):
        text = text[:-1]
    try:
        return float(Decimal(text))
    except (InvalidOperation, ValueError):
        return None


def safe_status(value) -> str:
    return normalize_text(value)


def build_header_index(headers: list) -> dict[str, int]:
    normalized = {}
    for index, header in enumerate(headers):
        key = normalize_header(header)
        if not key:
            continue
        if key not in normalized:
            normalized[key] = index
    return normalized


def find_header(idx: dict[str, int], key: str, required: bool = True) -> int | None:
    for alias in HEADER_ALIASES[key]:
        alias_key = normalize_header(alias)
        if alias_key in idx:
            return idx[alias_key]
    if required:
        raise KeyError(f"missing required header for {key}: {HEADER_ALIASES[key]}")
    return None


def row_value(row: tuple | list, index: int | None):
    if index is None or index < 0 or index >= len(row):
        return None
    return row[index]


def build_row_dict(headers: list[str], row: tuple | list) -> dict[str, object]:
    values: dict[str, object] = {}
    for index, header in enumerate(headers):
        if not header:
            continue
        values[header] = row[index] if index < len(row) else None
    return values


def pick_row_value(row_dict: dict[str, object], key: str):
    for alias in HEADER_ALIASES[key]:
        if has_value(row_dict.get(alias)):
            return row_dict.get(alias)
    normalized_idx: dict[str, object] = {}
    for header, value in row_dict.items():
        header_key = normalize_header(header)
        if header_key and header_key not in normalized_idx:
            normalized_idx[header_key] = value
    for alias in HEADER_ALIASES[key]:
        value = normalized_idx.get(normalize_header(alias))
        if has_value(value):
            return value
    return None


def pick_first_value(row_dicts: list[dict[str, object]], key: str):
    for row_dict in row_dicts:
        if not row_dict:
            continue
        value = pick_row_value(row_dict, key)
        if has_value(value):
            return value
    return None


def project_row_to_headers(row_dict: dict[str, object], headers: list[str]) -> list[object]:
    normalized_idx: dict[str, object] = {}
    for header, value in row_dict.items():
        header_key = normalize_header(header)
        if header_key and header_key not in normalized_idx:
            normalized_idx[header_key] = value
    return [row_dict.get(header, normalized_idx.get(normalize_header(header))) for header in headers]


def auto_width(ws, max_width: int = 28) -> None:
    widths: dict[int, int] = {}
    for row in ws.iter_rows():
        for cell in row:
            if cell.value is None:
                continue
            widths[cell.column] = min(
                max(widths.get(cell.column, 0), len(str(cell.value)) + 2),
                max_width,
            )
    for col_idx, width in widths.items():
        ws.column_dimensions[get_column_letter(col_idx)].width = width


def style_header_row(ws, row_idx: int, col_count: int) -> None:
    for col in range(1, col_count + 1):
        cell = ws.cell(row_idx, col)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = CENTER
        cell.border = BORDER


def style_table(ws, start_row: int, headers: list[str], rows: list[list], percent_cols: set[str] | None = None, int_cols: set[str] | None = None, money_cols: set[str] | None = None) -> None:
    percent_cols = percent_cols or set()
    int_cols = int_cols or set()
    money_cols = money_cols or set()
    for j, header in enumerate(headers, 1):
        cell = ws.cell(start_row, j, header)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = CENTER
        cell.border = BORDER
    for i, row in enumerate(rows, start_row + 1):
        for j, value in enumerate(row, 1):
            cell = ws.cell(i, j, value)
            cell.border = BORDER
            cell.alignment = LEFT if j == 1 else CENTER
            header = headers[j - 1]
            if header in percent_cols and isinstance(value, (int, float)):
                cell.number_format = "0.00%"
            elif header in money_cols and isinstance(value, (int, float)):
                cell.number_format = "#,##0.00"
            elif header in int_cols and isinstance(value, (int, float)):
                cell.number_format = "#,##0"
    if rows:
        ws.auto_filter.ref = f"A{start_row}:{get_column_letter(len(headers))}{start_row + len(rows)}"


def sheet_has_keys(headers: list[str], required_keys: tuple[str, ...]) -> bool:
    idx = build_header_index(headers)
    try:
        for key in required_keys:
            find_header(idx, key)
    except KeyError:
        return False
    return True


def load_sheet_rows(workbook, sheet_name: str) -> tuple[list[str], list[tuple]]:
    ws = workbook[sheet_name]
    rows_iter = ws.iter_rows(min_row=1, values_only=True)
    try:
        header_row = next(rows_iter)
    except StopIteration as exc:
        raise RuntimeError(f"sheet is empty: {sheet_name}") from exc
    headers = [normalize_text(cell) for cell in header_row]
    rows = [row for row in rows_iter]
    return headers, rows


def workbook_has_latest_current_sheets(workbook) -> bool:
    return any(sheet_name in workbook.sheetnames for sheet_name in OPS_SHEET_NAMES + DAILY_SHEET_NAMES)


def load_named_sheet_slice(workbook, sheet_name: str, owner: str) -> SheetSlice:
    headers, source_rows = load_sheet_rows(workbook, sheet_name)
    idx = build_header_index(headers)
    owner_idx = find_header(idx, "owner")
    merchant_id_idx = find_header(idx, "merchant_id")
    full_name_idx = find_header(idx, "full_name", required=False)
    short_name_idx = find_header(idx, "short_name", required=False)
    status_idx = find_header(idx, "status", required=False)
    inventory_idx = find_header(idx, "inventory")
    avg_price_idx = find_header(idx, "avg_price", required=False)
    owner_norm = normalize_text(owner)

    filtered_rows: list[list] = []
    records: dict[str, Merchant] = {}
    for row in source_rows:
        row_owner = normalize_text(row_value(row, owner_idx))
        if row_owner != owner_norm:
            continue
        filtered_rows.append(list(row))
        merchant_id = normalize_merchant_id(row_value(row, merchant_id_idx))
        if not merchant_id:
            continue
        records[merchant_id] = Merchant(
            merchant_id=merchant_id,
            full_name=row_value(row, full_name_idx),
            short_name=row_value(row, short_name_idx),
            owner=row_owner,
            status=safe_status(row_value(row, status_idx)),
            cars=parse_num(row_value(row, inventory_idx)),
            avg_price=parse_float(row_value(row, avg_price_idx)),
        )
    return SheetSlice(source_name=sheet_name, headers=headers, rows=filtered_rows, records=records)


def load_owner_rows_by_id(workbook, candidate_names: tuple[str, ...], owner: str) -> tuple[str, list[str], dict[str, dict[str, object]], list[str]]:
    owner_norm = normalize_text(owner)
    for sheet_name in candidate_names:
        if sheet_name not in workbook.sheetnames:
            continue
        headers, source_rows = load_sheet_rows(workbook, sheet_name)
        if not sheet_has_keys(headers, ("merchant_id", "owner", "inventory")):
            continue
        by_id: dict[str, dict[str, object]] = {}
        order: list[str] = []
        for row in source_rows:
            row_dict = build_row_dict(headers, row)
            row_owner = normalize_text(pick_row_value(row_dict, "owner"))
            if row_owner != owner_norm:
                continue
            merchant_id = normalize_merchant_id(pick_row_value(row_dict, "merchant_id"))
            if not merchant_id:
                continue
            row_dict["__sheet_name__"] = sheet_name
            by_id[merchant_id] = row_dict
            if merchant_id not in order:
                order.append(merchant_id)
        return sheet_name, headers, by_id, order
    return "", [], {}, []


def load_latest_current_slice(workbook, owner: str) -> SheetSlice:
    ops_sheet, ops_headers, ops_by_id, ops_order = load_owner_rows_by_id(workbook, OPS_SHEET_NAMES, owner)
    daily_sheet, daily_headers, daily_by_id, daily_order = load_owner_rows_by_id(workbook, DAILY_SHEET_NAMES, owner)
    if not ops_by_id and not daily_by_id:
        raise RuntimeError("未在新版报表里识别到可用于周报对比的当前数据，请检查是否包含“商户本月累计数据”或“商户当日数据”。")

    display_headers = ops_headers or daily_headers
    display_idx = build_header_index(display_headers)
    display_inventory_idx = find_header(display_idx, "inventory", required=False)

    ordered_ids: list[str] = []
    for merchant_id in ops_order + daily_order:
        if merchant_id not in ordered_ids:
            ordered_ids.append(merchant_id)

    display_rows: list[list] = []
    records: dict[str, Merchant] = {}
    for merchant_id in ordered_ids:
        ops_row = ops_by_id.get(merchant_id)
        daily_row = daily_by_id.get(merchant_id)
        primary_row = ops_row or daily_row
        if not primary_row:
            continue
        if ops_row:
            display_row = project_row_to_headers(ops_row, display_headers)
        else:
            display_row = project_row_to_headers(daily_row, display_headers)

        # If a daily sheet exists, current-week inventory must come only from that sheet.
        # Merchants missing from the daily sheet are treated as 0 instead of falling back
        # to month-to-date inventory, otherwise the weekly "current inventory" is inflated.
        if daily_sheet:
            current_inventory = pick_row_value(daily_row or {}, "inventory") if daily_row else 0
            if current_inventory is None:
                current_inventory = 0
        else:
            current_inventory = pick_first_value([ops_row or {}], "inventory")
        if display_inventory_idx is not None:
            display_row[display_inventory_idx] = current_inventory
        display_rows.append(display_row)

        full_name = pick_first_value([ops_row or {}, daily_row or {}], "full_name")
        short_name = pick_first_value([ops_row or {}, daily_row or {}], "short_name")
        merchant_owner = normalize_text(pick_first_value([ops_row or {}, daily_row or {}], "owner")) or owner
        status = safe_status(pick_first_value([ops_row or {}, daily_row or {}], "status"))
        avg_price = parse_float(pick_first_value([ops_row or {}, daily_row or {}], "avg_price"))
        records[merchant_id] = Merchant(
            merchant_id=merchant_id,
            full_name=full_name,
            short_name=short_name,
            owner=merchant_owner,
            status=status,
            cars=parse_num(current_inventory),
            avg_price=avg_price,
        )

    source_parts = [sheet_name for sheet_name in [ops_sheet, daily_sheet] if sheet_name]
    source_name = " + ".join(source_parts) if source_parts else "当前周新版分页"
    return SheetSlice(source_name=source_name, headers=display_headers, rows=display_rows, records=records)


def load_single_input_slices(path: Path, owner: str) -> tuple[SheetSlice, SheetSlice, str]:
    workbook = load_workbook(path, read_only=True, data_only=False)
    try:
        has_last = "上周" in workbook.sheetnames
        has_curr = "本周" in workbook.sheetnames
        has_latest = workbook_has_latest_current_sheets(workbook)
        if has_last and has_curr:
            return load_named_sheet_slice(workbook, "上周", owner), load_named_sheet_slice(workbook, "本周", owner), "legacy_single_workbook"
        if has_last and has_latest:
            return load_named_sheet_slice(workbook, "上周", owner), load_latest_current_slice(workbook, owner), "hybrid_single_workbook"
        raise RuntimeError("单文件模式下，周报文件需要包含“上周+本周”，或“上周+新版当前分页（商户本月累计数据/商户当日数据）”。")
    finally:
        workbook.close()


def load_current_state_slice(path: Path, owner: str) -> SheetSlice:
    workbook = load_workbook(path, read_only=True, data_only=False)
    try:
        if "本周" in workbook.sheetnames:
            return load_named_sheet_slice(workbook, "本周", owner)
        if workbook_has_latest_current_sheets(workbook):
            return load_latest_current_slice(workbook, owner)
        if "上周" in workbook.sheetnames:
            return load_named_sheet_slice(workbook, "上周", owner)
        raise RuntimeError(f"无法从文件中识别当前状态数据：{path.name}")
    finally:
        workbook.close()


def load_slices(input_path: Path | None, last_input: Path | None, curr_input: Path | None, owner: str) -> tuple[SheetSlice, SheetSlice, str]:
    if last_input and curr_input:
        last_slice = load_current_state_slice(last_input, owner)
        curr_slice = load_current_state_slice(curr_input, owner)
        last_slice.source_name = f"{last_input.name}::{last_slice.source_name}"
        curr_slice.source_name = f"{curr_input.name}::{curr_slice.source_name}"
        return last_slice, curr_slice, "dual_workbook_compare"
    if input_path is None:
        raise RuntimeError("请提供单个周报文件，或同时提供 --last-input 和 --curr-input。")
    last_slice, curr_slice, mode = load_single_input_slices(input_path, owner)
    last_slice.source_name = f"{input_path.name}::{last_slice.source_name}"
    curr_slice.source_name = f"{input_path.name}::{curr_slice.source_name}"
    return last_slice, curr_slice, mode


def load_market_cluster_index(path: Path | None) -> dict[str, dict[str, object]]:
    if path is None:
        return {}
    summary_path = path
    if not summary_path.exists():
        return {}
    payload = json.loads(summary_path.read_text(encoding="utf-8"))
    markets = payload.get("markets", [])
    if not isinstance(markets, list):
        return {}
    index: dict[str, dict[str, object]] = {}
    for market in markets:
        if not isinstance(market, dict):
            continue
        merchant_ids = market.get("merchant_ids", [])
        if not isinstance(merchant_ids, list):
            continue
        info = {
            "market_id": normalize_text(market.get("market_id") or market.get("marketId")),
            "market_label": normalize_text(market.get("market_label") or market.get("marketLabel")),
            "district": normalize_text(market.get("district")) or "未识别区县",
            "market_type": normalize_text(market.get("market_type") or market.get("marketType")),
            "merchant_count": parse_num(market.get("merchant_count") or market.get("merchantCount")),
        }
        for raw_merchant_id in merchant_ids:
            merchant_id = normalize_merchant_id(raw_merchant_id)
            if merchant_id:
                index[merchant_id] = info
    return index


def market_group_info(market_info: dict[str, object] | None) -> tuple[str, str, str, bool]:
    district = normalize_text((market_info or {}).get("district")) or "未识别区县"
    market_type = normalize_text((market_info or {}).get("market_type")) or normalize_text((market_info or {}).get("marketType"))
    market_id = normalize_text((market_info or {}).get("market_id")) or normalize_text((market_info or {}).get("marketId"))
    market_name = normalize_text((market_info or {}).get("market_label")) or normalize_text((market_info or {}).get("marketLabel")) or market_id
    merchant_count = parse_num((market_info or {}).get("merchant_count") or (market_info or {}).get("merchantCount"))

    outside_summary = False
    if not market_id:
        outside_summary = True
    elif market_type == "场外商户":
        outside_summary = True
    elif merchant_count and merchant_count <= MARKET_CLUSTER_OUTSIDE_THRESHOLD:
        outside_summary = True

    if outside_summary:
        return f"outside::{district}", "", f"{district}-场外商户汇总", True
    return f"market::{market_id}", market_id, market_name or market_id, False


def market_compare_record_name(record: dict[str, object]) -> str:
    short_name = normalize_text(record.get("short_name"))
    if short_name:
        return short_name
    full_name = normalize_text(record.get("full_name"))
    if full_name:
        return full_name
    merchant_id = normalize_merchant_id(record.get("merchant_id"))
    return f"商户ID {merchant_id}" if merchant_id else "未命名商户"


def market_compare_sort_key(record: dict[str, object], category_key: str) -> tuple[int, int, str]:
    old_inventory = parse_num(record.get("old_inventory"))
    new_inventory = parse_num(record.get("new_inventory"))
    if category_key == "signed_off":
        primary = old_inventory
        secondary = new_inventory
    else:
        primary = new_inventory
        secondary = old_inventory
    return (-primary, -secondary, market_compare_record_name(record))


def market_compare_list_text(records: list[dict[str, object]], mode: str) -> str:
    if not records:
        return ""
    lines: list[str] = []
    for record in records:
        merchant_name = market_compare_record_name(record)
        merchant_id = normalize_merchant_id(record.get("merchant_id"))
        old_inventory = parse_num(record.get("old_inventory"))
        new_inventory = parse_num(record.get("new_inventory"))
        delta = new_inventory - old_inventory
        merchant_label = f"{merchant_name}({merchant_id})" if merchant_id else merchant_name
        if mode == "signed_off":
            lines.append(f"{merchant_label} {old_inventory}->0")
        elif mode == "flat":
            lines.append(f"{merchant_label} {old_inventory}->{new_inventory}")
        else:
            sign = "+" if delta > 0 else ""
            lines.append(f"{merchant_label} {old_inventory}->{new_inventory} ({sign}{delta})")
    return "\n".join(lines)


def market_compare_totals(records: list[dict[str, object]]) -> tuple[int, int, int, int]:
    count = len(records)
    old_inventory = sum(parse_num(record.get("old_inventory")) for record in records)
    new_inventory = sum(parse_num(record.get("new_inventory")) for record in records)
    return count, old_inventory, new_inventory, new_inventory - old_inventory


def weighted_avg_price(records: list[dict[str, object]], prefix: str) -> float | None:
    weighted_sum = 0.0
    weight_total = 0
    for record in records:
        inventory = parse_num(record.get(f"{prefix}_inventory"))
        avg_price = parse_float(record.get(f"{prefix}_avg_price"))
        if inventory > 0 and avg_price is not None:
            weighted_sum += avg_price * inventory
            weight_total += inventory
    if weight_total <= 0:
        return None
    return weighted_sum / weight_total


def build_market_compare_summary(
    last_records: dict[str, Merchant],
    curr_records: dict[str, Merchant],
    market_cluster_index: dict[str, dict[str, object]],
) -> MarketCompareSummary:
    grouped: dict[str, MarketCompareGroup] = {}
    all_ids = sorted(set(last_records) | set(curr_records))

    for merchant_id in all_ids:
        last_record = last_records.get(merchant_id, Merchant(merchant_id, None, None, None, "", 0))
        curr_record = curr_records.get(merchant_id, Merchant(merchant_id, None, None, None, "", 0))
        old_inventory = last_record.cars
        new_inventory = curr_record.cars
        old_has_cars = old_inventory > 0
        new_has_cars = new_inventory > 0

        category_key = ""
        if old_has_cars and not new_has_cars:
            category_key = "signed_off"
        elif old_has_cars and new_has_cars:
            category_key = "retained"
        elif not old_has_cars and new_has_cars:
            category_key = "new"
        if not category_key:
            continue

        market_info = market_cluster_index.get(merchant_id) or {}
        group_key, market_id, market_name, outside_summary = market_group_info(market_info)
        district = normalize_text(market_info.get("district")) or "未识别区县"
        market_type = "场外商户汇总" if outside_summary else (normalize_text(market_info.get("market_type")) or "市场")
        group = grouped.get(group_key)
        if not group:
            group = MarketCompareGroup(
                group_key=group_key,
                market_id=market_id,
                market_name=market_name,
                district=district,
                market_type=market_type,
                outside_summary=outside_summary,
                total_count=0,
                signed_off_records=[],
                retained_records=[],
                new_records=[],
            )
            grouped[group_key] = group

        record = {
            "merchant_id": merchant_id,
            "full_name": curr_record.full_name or last_record.full_name,
            "short_name": curr_record.short_name or last_record.short_name,
            "owner": curr_record.owner or last_record.owner,
            "old_status": last_record.status,
            "new_status": curr_record.status,
            "old_inventory": old_inventory,
            "new_inventory": new_inventory,
            "old_avg_price": last_record.avg_price,
            "new_avg_price": curr_record.avg_price,
        }
        group.total_count += 1
        if category_key == "signed_off":
            group.signed_off_records.append(record)
        elif category_key == "retained":
            group.retained_records.append(record)
        else:
            group.new_records.append(record)

    groups = list(grouped.values())
    for group in groups:
        group.signed_off_records.sort(key=lambda record: market_compare_sort_key(record, "signed_off"))
        group.retained_records.sort(key=lambda record: market_compare_sort_key(record, "retained"))
        group.new_records.sort(key=lambda record: market_compare_sort_key(record, "new"))

    groups.sort(
        key=lambda group: (
            -len(group.retained_records),
            -len(group.signed_off_records),
            -group.total_count,
            -len(group.new_records),
            group.market_name,
        )
    )

    retained_records = [record for group in groups for record in group.retained_records]
    signed_off_records = [record for group in groups for record in group.signed_off_records]
    new_records = [record for group in groups for record in group.new_records]

    retained_increased = [record for record in retained_records if parse_num(record.get("new_inventory")) - parse_num(record.get("old_inventory")) > 0]
    retained_decreased = [record for record in retained_records if parse_num(record.get("new_inventory")) - parse_num(record.get("old_inventory")) < 0]
    retained_flat = [record for record in retained_records if parse_num(record.get("new_inventory")) - parse_num(record.get("old_inventory")) == 0]
    retained_drop_gte3 = [record for record in retained_decreased if parse_num(record.get("new_inventory")) - parse_num(record.get("old_inventory")) <= -3]

    retained_count, retained_old_inventory, retained_new_inventory, retained_delta = market_compare_totals(retained_records)
    retained_increased_count, _, _, retained_increased_delta = market_compare_totals(retained_increased)
    retained_decreased_count, _, _, retained_decreased_delta = market_compare_totals(retained_decreased)
    retained_flat_count, _, _, _ = market_compare_totals(retained_flat)
    retained_drop_gte3_count, _, _, retained_drop_gte3_delta = market_compare_totals(retained_drop_gte3)
    signed_off_count, signed_off_old_inventory, signed_off_new_inventory, signed_off_delta = market_compare_totals(signed_off_records)
    new_count, new_old_inventory, new_new_inventory, new_delta = market_compare_totals(new_records)

    return MarketCompareSummary(
        groups=groups,
        matched_market_count=len(groups),
        retained_count=retained_count,
        retained_old_inventory=retained_old_inventory,
        retained_new_inventory=retained_new_inventory,
        retained_delta=retained_delta,
        retained_increased_count=retained_increased_count,
        retained_increased_delta=retained_increased_delta,
        retained_decreased_count=retained_decreased_count,
        retained_decreased_delta=retained_decreased_delta,
        retained_flat_count=retained_flat_count,
        retained_drop_gte3_count=retained_drop_gte3_count,
        retained_drop_gte3_delta=retained_drop_gte3_delta,
        signed_off_count=signed_off_count,
        signed_off_loss_inventory=abs(signed_off_delta),
        new_count=new_count,
        new_old_inventory=new_old_inventory,
        new_new_inventory=new_new_inventory,
        new_delta=new_delta,
    )


def write_market_compare_sheet(workbook: Workbook, owner: str, last_slice: SheetSlice, curr_slice: SheetSlice, summary: MarketCompareSummary) -> None:
    ws = workbook.create_sheet("地图对比分析")
    ws["A1"] = "地图市场对比分析"
    ws["A1"].font = Font(size=14, bold=True)
    ws["A2"] = f"口径：C2负责人 = {owner}"
    ws["A3"] = f"上周来源：{last_slice.source_name}"
    ws["A4"] = f"本周来源：{curr_slice.source_name}"
    ws["A5"] = "规则：复用地图市场规划口径，按市场ID聚合；<=3家市场并入所在区“场外商户汇总”。"

    summary_headers = ["指标", "数值", "说明"]
    summary_rows = [
        ["命中市场/场外分组数", summary.matched_market_count, "市场ID分组数，已含各区场外商户汇总"],
        ["存量商户数", summary.retained_count, f"旧车源 {summary.retained_old_inventory} 台 -> 新车源 {summary.retained_new_inventory} 台，净变化 {summary.retained_delta:+d} 台"],
        ["存量增长商户数", summary.retained_increased_count, f"合计净增 {summary.retained_increased_delta:+d} 台"],
        ["存量下降商户数", summary.retained_decreased_count, f"合计净减 {abs(summary.retained_decreased_delta)} 台"],
        ["存量持平商户数", summary.retained_flat_count, "旧车源与新车源相同"],
        ["存量下降≥3台商户数", summary.retained_drop_gte3_count, f"合计净减 {abs(summary.retained_drop_gte3_delta)} 台"],
        ["掉签商户数", summary.signed_off_count, f"流失车源 {summary.signed_off_loss_inventory} 台"],
        ["新增商户数", summary.new_count, f"旧车源 {summary.new_old_inventory} 台 -> 新车源 {summary.new_new_inventory} 台，净增 {summary.new_delta:+d} 台"],
    ]
    style_table(ws, 7, summary_headers, summary_rows, int_cols={"数值"})
    for row_idx in range(8, 8 + len(summary_rows)):
        ws.cell(row_idx, 3).alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)

    detail_headers = [
        "市场ID",
        "市场名称",
        "区县",
        "市场类型",
        "涉及商户数",
        "掉签商户数",
        "掉签流失车源",
        "存量商户数",
        "存量旧车源",
        "存量新车源",
        "存量净变化",
        "存量旧车均价",
        "存量新车均价",
        "存量增长商户数",
        "存量增长车源",
        "存量下降商户数",
        "存量下降车源",
        "存量持平商户数",
        "下降≥3台商户数",
        "下降≥3台减少车源",
        "新增商户数",
        "新增前车源",
        "新增后车源",
        "新增净增车源",
        "掉签名单",
        "存量增长名单",
        "存量下降名单",
        "存量持平名单",
        "新增名单",
    ]
    detail_rows: list[list[object]] = []
    for group in summary.groups:
        retained_increased = [record for record in group.retained_records if parse_num(record.get("new_inventory")) - parse_num(record.get("old_inventory")) > 0]
        retained_decreased = [record for record in group.retained_records if parse_num(record.get("new_inventory")) - parse_num(record.get("old_inventory")) < 0]
        retained_flat = [record for record in group.retained_records if parse_num(record.get("new_inventory")) - parse_num(record.get("old_inventory")) == 0]
        retained_drop_gte3 = [record for record in retained_decreased if parse_num(record.get("new_inventory")) - parse_num(record.get("old_inventory")) <= -3]

        signed_off_count, _, _, signed_off_delta = market_compare_totals(group.signed_off_records)
        retained_count, retained_old_inventory, retained_new_inventory, retained_delta = market_compare_totals(group.retained_records)
        retained_increased_count, _, _, retained_increased_delta = market_compare_totals(retained_increased)
        retained_decreased_count, _, _, retained_decreased_delta = market_compare_totals(retained_decreased)
        retained_flat_count, _, _, _ = market_compare_totals(retained_flat)
        retained_drop_gte3_count, _, _, retained_drop_gte3_delta = market_compare_totals(retained_drop_gte3)
        new_count, new_old_inventory, new_new_inventory, new_delta = market_compare_totals(group.new_records)

        detail_rows.append(
            [
                group.market_id,
                group.market_name,
                group.district,
                group.market_type,
                group.total_count,
                signed_off_count,
                abs(signed_off_delta),
                retained_count,
                retained_old_inventory,
                retained_new_inventory,
                retained_delta,
                weighted_avg_price(group.retained_records, "old"),
                weighted_avg_price(group.retained_records, "new"),
                retained_increased_count,
                retained_increased_delta,
                retained_decreased_count,
                abs(retained_decreased_delta),
                retained_flat_count,
                retained_drop_gte3_count,
                abs(retained_drop_gte3_delta),
                new_count,
                new_old_inventory,
                new_new_inventory,
                new_delta,
                market_compare_list_text(group.signed_off_records, "signed_off"),
                market_compare_list_text(retained_increased, "delta"),
                market_compare_list_text(retained_decreased, "delta"),
                market_compare_list_text(retained_flat, "flat"),
                market_compare_list_text(group.new_records, "delta"),
            ]
        )

    detail_start_row = 18
    style_table(
        ws,
        detail_start_row,
        detail_headers,
        detail_rows,
        money_cols={"存量旧车均价", "存量新车均价"},
        int_cols={
            "涉及商户数",
            "掉签商户数",
            "掉签流失车源",
            "存量商户数",
            "存量旧车源",
            "存量新车源",
            "存量净变化",
            "存量旧车均价",
            "存量新车均价",
            "存量增长商户数",
            "存量增长车源",
            "存量下降商户数",
            "存量下降车源",
            "存量持平商户数",
            "下降≥3台商户数",
            "下降≥3台减少车源",
            "新增商户数",
            "新增前车源",
            "新增后车源",
            "新增净增车源",
        },
    )
    if detail_rows:
        for row_idx in range(detail_start_row + 1, detail_start_row + 1 + len(detail_rows)):
            for col_idx in range(25, 30):
                ws.cell(row_idx, col_idx).alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
    ws.freeze_panes = f"A{detail_start_row + 1}"
    auto_width(ws, max_width=40)


def build_report(
    input_path: Path | None,
    output_path: Path,
    owner: str,
    last_input: Path | None = None,
    curr_input: Path | None = None,
    market_summary_path: Path | None = None,
) -> dict[str, int | float | str]:
    last_slice, curr_slice, input_mode = load_slices(input_path, last_input, curr_input, owner)
    last = last_slice.records
    curr = curr_slice.records
    all_ids = sorted(set(last) | set(curr))
    market_cluster_index = load_market_cluster_index(market_summary_path)
    market_compare_summary = build_market_compare_summary(last, curr, market_cluster_index)

    # 周报的合作/新增/减少/存量统一按车源是否为 0 判断，避免标签状态
    # 滞后导致“有车但沉睡”或“无车但风险”与明细页口径打架。
    last_coop = {merchant_id for merchant_id, record in last.items() if record.cars > 0}
    curr_coop = {merchant_id for merchant_id, record in curr.items() if record.cars > 0}
    retained_coop = last_coop & curr_coop
    new_coop = curr_coop - last_coop
    lost_coop = last_coop - curr_coop

    last_cars = sum(record.cars for record in last.values())
    curr_cars = sum(record.cars for record in curr.values())
    car_diff = curr_cars - last_cars
    retained_inventory_growth_ids = [
        merchant_id
        for merchant_id in all_ids
        if last.get(merchant_id, Merchant(merchant_id, None, None, owner, "", 0)).cars > 0
        and curr.get(merchant_id, Merchant(merchant_id, None, None, owner, "", 0)).cars
        > last.get(merchant_id, Merchant(merchant_id, None, None, owner, "", 0)).cars
    ]
    retained_inventory_growth_last_cars = sum(last[merchant_id].cars for merchant_id in retained_inventory_growth_ids)
    retained_inventory_growth_curr_cars = sum(curr[merchant_id].cars for merchant_id in retained_inventory_growth_ids)
    retained_inventory_growth_car_diff = retained_inventory_growth_curr_cars - retained_inventory_growth_last_cars
    retained_inventory_decline_ids = [
        merchant_id
        for merchant_id in all_ids
        if last.get(merchant_id, Merchant(merchant_id, None, None, owner, "", 0)).cars > 0
        and curr.get(merchant_id, Merchant(merchant_id, None, None, owner, "", 0)).cars > 0
        and curr.get(merchant_id, Merchant(merchant_id, None, None, owner, "", 0)).cars
        < last.get(merchant_id, Merchant(merchant_id, None, None, owner, "", 0)).cars
    ]
    retained_inventory_decline_last_cars = sum(last[merchant_id].cars for merchant_id in retained_inventory_decline_ids)
    retained_inventory_decline_curr_cars = sum(curr[merchant_id].cars for merchant_id in retained_inventory_decline_ids)
    retained_inventory_decline_car_diff = retained_inventory_decline_curr_cars - retained_inventory_decline_last_cars
    signed_off_inventory_ids = [
        merchant_id
        for merchant_id in all_ids
        if last.get(merchant_id, Merchant(merchant_id, None, None, owner, "", 0)).cars > 0
        and curr.get(merchant_id, Merchant(merchant_id, None, None, owner, "", 0)).cars == 0
    ]
    signed_off_inventory_last_cars = sum(last[merchant_id].cars for merchant_id in signed_off_inventory_ids)
    signed_off_inventory_car_diff = -signed_off_inventory_last_cars
    recovery_inventory_ids = [
        merchant_id
        for merchant_id in all_ids
        if last.get(merchant_id, Merchant(merchant_id, None, None, owner, "", 0)).cars == 0
        and curr.get(merchant_id, Merchant(merchant_id, None, None, owner, "", 0)).cars > 0
    ]
    recovery_inventory_curr_cars = sum(curr[merchant_id].cars for merchant_id in recovery_inventory_ids)
    inventory_breakdown_diff = (
        retained_inventory_growth_car_diff
        + retained_inventory_decline_car_diff
        + signed_off_inventory_car_diff
        + recovery_inventory_curr_cars
    )

    risk_rows: list[list] = []
    risk_ids: set[str] = set()
    recovery_rows: list[list] = []
    retained_growth_rows: list[list] = []
    drop_rows: list[list] = []
    low_rows: list[list] = []

    for merchant_id in retained_inventory_growth_ids:
        last_record = last[merchant_id]
        curr_record = curr[merchant_id]
        retained_growth_rows.append(
            [
                merchant_id,
                curr_record.full_name or last_record.full_name,
                curr_record.short_name or last_record.short_name,
                curr_record.owner or last_record.owner or owner,
                last_record.cars,
                curr_record.cars,
                curr_record.cars - last_record.cars,
                last_record.avg_price,
                curr_record.avg_price,
            ]
        )

    for merchant_id in all_ids:
        last_record = last.get(merchant_id, Merchant(merchant_id, None, None, owner, "", 0))
        curr_record = curr.get(merchant_id, Merchant(merchant_id, None, None, owner, "", 0))
        full_name = curr_record.full_name or last_record.full_name
        short_name = curr_record.short_name or last_record.short_name
        merchant_owner = curr_record.owner or last_record.owner or owner
        diff = curr_record.cars - last_record.cars

        # 风险池只按车源归零判断，不把状态异常但仍在营的商户算进去。
        is_risk = last_record.cars > 0 and curr_record.cars == 0
        if is_risk:
            risk_ids.add(merchant_id)
            risk_rows.append([merchant_id, full_name, short_name, merchant_owner, last_record.cars, curr_record.cars, diff, last_record.avg_price, curr_record.avg_price])

        # 回捞及新签只按车源恢复/新增判断，不按状态进入合作判断。
        if last_record.cars == 0 and curr_record.cars > 0:
            recovery_rows.append([merchant_id, full_name, short_name, merchant_owner, last_record.cars, curr_record.cars, diff, last_record.avg_price, curr_record.avg_price])

    for merchant_id in all_ids:
        if merchant_id in risk_ids:
            continue
        last_record = last.get(merchant_id, Merchant(merchant_id, None, None, owner, "", 0))
        curr_record = curr.get(merchant_id, Merchant(merchant_id, None, None, owner, "", 0))
        diff = curr_record.cars - last_record.cars
        if diff <= -3:
            full_name = curr_record.full_name or last_record.full_name
            short_name = curr_record.short_name or last_record.short_name
            merchant_owner = curr_record.owner or last_record.owner or owner
            drop_rows.append([merchant_id, full_name, short_name, merchant_owner, last_record.cars, curr_record.cars, diff, last_record.avg_price, curr_record.avg_price])

    for merchant_id in sorted(retained_coop):
        last_record = last[merchant_id]
        curr_record = curr[merchant_id]
        if curr_record.cars < 5:
            low_rows.append(
                [
                    merchant_id,
                    curr_record.full_name or last_record.full_name,
                    curr_record.short_name or last_record.short_name,
                    curr_record.owner,
                    last_record.cars,
                    curr_record.cars,
                    curr_record.cars - last_record.cars,
                    last_record.avg_price,
                    curr_record.avg_price,
                ]
            )

    risk_rows.sort(key=lambda row: (row[6], row[5], row[1] or ""))
    recovery_rows.sort(key=lambda row: (-row[5], row[1] or ""))
    retained_growth_rows.sort(key=lambda row: (-row[6], -row[5], row[1] or ""))
    drop_rows.sort(key=lambda row: (row[6], row[1] or ""))
    low_rows.sort(key=lambda row: (row[5], row[1] or ""))

    drop_total = sum(-row[6] for row in drop_rows)
    low_ratio = (len(low_rows) / len(retained_coop)) if retained_coop else 0

    summary_headers = ["指标", "上周", "本周", "变化值", "环比变化%"]
    summary_rows = [
        ["车源总数", last_cars, curr_cars, car_diff, (car_diff / last_cars) if last_cars else None],
        [
            "存量商户增发",
            retained_inventory_growth_last_cars,
            retained_inventory_growth_curr_cars,
            retained_inventory_growth_car_diff,
            (retained_inventory_growth_car_diff / retained_inventory_growth_last_cars) if retained_inventory_growth_last_cars else None,
        ],
        [
            "存量商户减发",
            retained_inventory_decline_last_cars,
            retained_inventory_decline_curr_cars,
            retained_inventory_decline_car_diff,
            (retained_inventory_decline_car_diff / retained_inventory_decline_last_cars) if retained_inventory_decline_last_cars else None,
        ],
        [
            "掉签归零流失",
            signed_off_inventory_last_cars,
            0,
            signed_off_inventory_car_diff,
            (signed_off_inventory_car_diff / signed_off_inventory_last_cars) if signed_off_inventory_last_cars else None,
        ],
        ["回捞及新签发车", 0, recovery_inventory_curr_cars, recovery_inventory_curr_cars, None],
        ["车源变化拆解校验", None, None, inventory_breakdown_diff, None],
        ["合作商家数", len(last_coop), len(curr_coop), len(curr_coop) - len(last_coop), ((len(curr_coop) - len(last_coop)) / len(last_coop)) if last_coop else None],
        ["新增合作商家数", None, len(new_coop), None, None],
        ["回捞及新签商家数", None, len(recovery_rows), None, None],
        ["减少合作商家数", None, len(lost_coop), None, None],
        ["存量合作商家数", None, len(retained_coop), None, None],
        ["掉签及沉睡商家数", None, len(risk_rows), None, None],
        ["下降≥3台商户数", None, len(drop_rows), None, None],
        ["下降≥3台总下降车源数", None, drop_total, None, None],
        ["存量<5台商家数", None, len(low_rows), None, None],
        ["存量<5台占比", None, low_ratio, None, None],
    ]

    workbook = Workbook()
    workbook.remove(workbook.active)

    for title, slice_data in [("上周", last_slice), ("本周", curr_slice)]:
        ws = workbook.create_sheet(title)
        for j, header in enumerate(slice_data.headers, 1):
            ws.cell(1, j, header)
        style_header_row(ws, 1, len(slice_data.headers))
        for i, row in enumerate(slice_data.rows, 2):
            for j, value in enumerate(row, 1):
                ws.cell(i, j, value).border = BORDER
        ws.freeze_panes = "A2"
        if slice_data.rows:
            ws.auto_filter.ref = f"A1:{get_column_letter(len(slice_data.headers))}{len(slice_data.rows) + 1}"
        auto_width(ws)

    ws = workbook.create_sheet("汇总对比")
    ws["A1"] = "周报 Skills 分析汇总"
    ws["A1"].font = Font(size=14, bold=True)
    ws["A2"] = f"口径：C2负责人 = {owner}"
    ws["A3"] = f"上周来源：{last_slice.source_name}"
    ws["A4"] = f"本周来源：{curr_slice.source_name}"
    ws["A5"] = f"生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
    summary_start_row = 7
    style_table(ws, summary_start_row, summary_headers, summary_rows, percent_cols={"环比变化%"}, int_cols={"上周", "本周", "变化值"})
    for row_idx in range(summary_start_row + 1, summary_start_row + 1 + len(summary_rows)):
        metric = ws.cell(row_idx, 1).value
        if metric == "存量<5台占比":
            ws.cell(row_idx, 3).number_format = "0.00%"
        elif metric in {"车源总数", "存量商户增发", "存量商户减发", "掉签归零流失", "合作商家数"}:
            ws.cell(row_idx, 5).number_format = "0.00%"
        else:
            ws.cell(row_idx, 3).number_format = "#,##0"
        for col_idx in range(1, 6):
            ws.cell(row_idx, col_idx).border = BORDER
    ws.freeze_panes = f"A{summary_start_row + 1}"
    auto_width(ws)

    write_market_compare_sheet(workbook, owner, last_slice, curr_slice, market_compare_summary)

    detail_headers = ["商户ID", "商户全称", "商户简称", "C2负责人", "上周车源", "本周车源数", "差值", "上周在售车均价", "本周在售车均价"]
    retained_growth_headers = ["商户ID", "商户全称", "商户简称", "C2负责人", "上周车源", "本周车源数", "增发台数", "上周在售车均价", "本周在售车均价"]
    ws = workbook.create_sheet("存量商户增发")
    ws["A1"] = "存量商户增发"
    ws["A1"].font = Font(size=14, bold=True)
    style_table(ws, 3, retained_growth_headers, retained_growth_rows, int_cols={"上周车源", "本周车源数", "增发台数"}, money_cols={"上周在售车均价", "本周在售车均价"})
    ws.freeze_panes = "A4"
    auto_width(ws)

    for title, rows in [
        ("掉签及沉睡", risk_rows),
        ("回捞及新签", recovery_rows),
        ("库存下滑≥3", drop_rows),
        ("存量<5", low_rows),
    ]:
        ws = workbook.create_sheet(title)
        ws["A1"] = title
        ws["A1"].font = Font(size=14, bold=True)
        style_table(ws, 3, detail_headers, rows, int_cols={"上周车源", "本周车源数", "差值"}, money_cols={"上周在售车均价", "本周在售车均价"})
        ws.freeze_panes = "A4"
        auto_width(ws)

    workbook.save(output_path)
    return {
        "input_mode": input_mode,
        "last_source": last_slice.source_name,
        "curr_source": curr_slice.source_name,
        "last_cars": last_cars,
        "curr_cars": curr_cars,
        "car_diff": car_diff,
        "retained_inventory_growth_last_cars": retained_inventory_growth_last_cars,
        "retained_inventory_growth_curr_cars": retained_inventory_growth_curr_cars,
        "retained_inventory_growth_car_diff": retained_inventory_growth_car_diff,
        "retained_growth_rows": len(retained_growth_rows),
        "retained_inventory_decline_last_cars": retained_inventory_decline_last_cars,
        "retained_inventory_decline_curr_cars": retained_inventory_decline_curr_cars,
        "retained_inventory_decline_car_diff": retained_inventory_decline_car_diff,
        "signed_off_inventory_last_cars": signed_off_inventory_last_cars,
        "signed_off_inventory_car_diff": signed_off_inventory_car_diff,
        "recovery_inventory_curr_cars": recovery_inventory_curr_cars,
        "inventory_breakdown_diff": inventory_breakdown_diff,
        "new_coop": len(new_coop),
        "recovery_rows": len(recovery_rows),
        "lost_coop": len(lost_coop),
        "retained_coop": len(retained_coop),
        "risk_rows": len(risk_rows),
        "drop_rows": len(drop_rows),
        "low_rows": len(low_rows),
        "drop_total": drop_total,
        "market_compare_groups": market_compare_summary.matched_market_count,
        "market_retained_count": market_compare_summary.retained_count,
        "market_signed_off_count": market_compare_summary.signed_off_count,
        "market_new_count": market_compare_summary.new_count,
    }


def default_output_path(input_path: Path | None, last_input: Path | None, curr_input: Path | None, owner: str) -> Path:
    if curr_input:
        stem = curr_input.stem
    elif input_path:
        stem = input_path.stem
    elif last_input:
        stem = last_input.stem
    else:
        stem = "weekly_report"
    owner_label = owner.strip() or "全部负责人"
    return DEFAULT_REPORT_OUTPUT_DIR / f"{stem}_周报分析_{owner_label}.xlsx"


def execution_manifest(workbook_path: Path, owner: str, cutoff: str,
                       include_inventory_decline: bool = False) -> dict:
    """Read the generated comparison once; freeze real ranges and complete payloads.

    This does not modify the workbook or attest to the supplied business cutoff.
    """
    date.fromisoformat(cutoff)
    if not owner.strip():
        raise ValueError("owner must not be blank")
    headers = ["商户ID", "商户全称", "商户简称", "C2负责人", "上周车源", "本周车源数", "差值", "上周在售车均价", "本周在售车均价"]
    result = {"schema": "weekly-table-source.v1", "owner": owner, "cutoff": cutoff,
              "source_file": str(workbook_path.resolve()),
              "source_sha256": hashlib.sha256(workbook_path.read_bytes()).hexdigest(), "tables": {}}
    wb = load_workbook(workbook_path, read_only=True, data_only=False)
    try:
        tables = [("recovery_new", "回捞及新签"), ("dropped_sleeping", "掉签及沉睡")]
        if include_inventory_decline:
            tables.append(("inventory_decline", "库存下滑≥3"))
        for key, name in tables:
            ws = wb[name]
            cells = list(ws.iter_rows(max_col=len(headers)))
            matches = [i for i, row in enumerate(cells) if [c.value for c in row] == headers]
            if len(matches) != 1:
                raise ValueError(f"{name}: require exactly one actual header row")
            start = matches[0]
            end = max([start] + [i for i in range(start + 1, len(cells)) if any(c.value is not None for c in cells[i])])
            rows = [[c.value for c in row] for row in cells[start + 1:end + 1]]
            ids = []
            for row in rows:
                merchant_id = normalize_merchant_id(row[0])
                if not merchant_id or str(row[3]).strip() != owner.strip():
                    raise ValueError(f"{name}: blank ID or mismatched owner in detail range")
                if any(isinstance(v, str) and v.startswith("=") for v in row):
                    raise ValueError(f"{name}: unresolved formula in comparison values")
                if key == "inventory_decline":
                    # A retained-stock decline is not a dropped-to-zero merchant.
                    stock = row[4:7]
                    if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in stock):
                        raise ValueError(f"{name}: stock/delta must be numeric, not missing")
                    before, after, delta = stock
                    if not (before > 0 and after > 0 and delta <= -3 and after - before == delta):
                        raise ValueError(f"{name}: not a retained inventory decline >=3")
                ids.append(merchant_id)
            if len(ids) != len(set(ids)):
                raise ValueError(f"{name}: duplicate merchant ID")
            stream = io.StringIO()
            csv.writer(stream, delimiter="\t", lineterminator="\n").writerows(rows)
            payload = stream.getvalue()
            result["tables"][key] = {"sheet": name, "source_range": f"A{start + 1}:I{end + 1}",
                "header_row": start + 1, "headers": headers, "rows": rows,
                "detail_row_count": len(rows), "native_total_rows": len(rows) + 1,
                "column_count": len(headers), "merchant_ids": ids,
                "number_formats": [c.number_format for c in cells[min(start + 1, end)]],
                "values_tsv": payload, "values_sha256": hashlib.sha256(payload.encode()).hexdigest()}
    finally:
        wb.close()
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the weekly workbook with legacy and latest report compatibility.")
    parser.add_argument("input", nargs="?", type=Path, help="Single workbook path. Supports legacy 上周+本周 or hybrid 上周+新版分页.")
    parser.add_argument("--last-input", type=Path, default=None, help="Previous workbook path for dual-file compare mode")
    parser.add_argument("--curr-input", type=Path, default=None, help="Current workbook path for dual-file compare mode")
    parser.add_argument("--output", type=Path, default=None, help="Output xlsx path, defaults to ~/Downloads")
    parser.add_argument("--owner", required=True, help="C2负责人；必须由运行配置显式提供")
    parser.add_argument("--market-summary", type=Path, default=None, help="可选：当前区域的地图市场拆分 summary JSON；不提供则跳过市场维度")
    parser.add_argument("--manifest-output", type=Path, help="冻结实际表头行、完整ID/值及复制范围的JSON输出")
    parser.add_argument("--cutoff", help="已核验本期快照日 YYYY-MM-DD；生成manifest时必填")
    parser.add_argument("--manifest-only", action="store_true", help="仅读取--output指定的既有比较工作簿，不重建或改写")
    parser.add_argument("--include-inventory-decline", action="store_true", help="新版周报：manifest增加库存下滑≥3全量明细（不改变Excel）")
    args = parser.parse_args()
    if args.manifest_output and not args.cutoff:
        parser.error("--manifest-output requires the verified --cutoff")
    if args.manifest_output:
        try:
            date.fromisoformat(args.cutoff)
        except ValueError:
            parser.error("--cutoff must be YYYY-MM-DD")
        if args.manifest_output.suffix.lower() != ".json":
            parser.error("--manifest-output must be a separate .json file")
    if args.manifest_only and not (args.output and args.manifest_output):
        parser.error("--manifest-only requires --output and --manifest-output")

    input_path = args.input.expanduser() if args.input else None
    last_input = args.last_input.expanduser() if args.last_input else None
    curr_input = args.curr_input.expanduser() if args.curr_input else None
    market_summary_path = args.market_summary.expanduser() if args.market_summary else None
    output_path = args.output.expanduser() if args.output else default_output_path(input_path, last_input, curr_input, args.owner)
    if args.manifest_output and args.manifest_output.resolve() == output_path.resolve():
        parser.error("manifest must not overwrite the comparison workbook")
    output_path.parent.mkdir(parents=True, exist_ok=True)

    if not args.manifest_only:
        summary = build_report(input_path, output_path, args.owner, last_input, curr_input, market_summary_path)
        print(output_path)
        print(summary)
    if args.manifest_output:
        manifest = execution_manifest(output_path, args.owner, args.cutoff,
                                      include_inventory_decline=args.include_inventory_decline)
        args.manifest_output.parent.mkdir(parents=True, exist_ok=True)
        args.manifest_output.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Frozen table source: {args.manifest_output}")


if __name__ == "__main__":
    main()
