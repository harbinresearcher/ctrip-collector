"""Export the selected desktop task without following paths embedded in reports."""
import csv
import io
import json
from pathlib import Path

from app_hotel_batch import open_hotel_batch_csv
from hotel_review_bundle import summary_csv
from hotel_list_export import hotel_list_rows
from hotel_quote_export import csv_cell, quote_rows


COLLECTIONS = {
    'android_restaurant_list_snapshot': 'restaurants',
    'android_shopping_list_snapshot': 'shops',
    'android_city_mustsee_snapshot': 'objects',
    'android_search_product_snapshot': 'products',
}
DETAILS = {'android_restaurant_detail_snapshot', 'android_shopping_detail_snapshot'}
EXPORTS = {
    **dict.fromkeys((*COLLECTIONS, *DETAILS), '导出数据 CSV'),
    'android_hotel_list_snapshot': '导出酒店列表 CSV',
    'android_hotel_detail_snapshot': '导出房型报价 CSV',
    'android_hotel_detail_batch': '导出批次报价 CSV',
}


def report_rows(result):
    source = result['source_method']
    filename = Path(result.get('report_file') or '').name
    if source == 'android_hotel_list_snapshot':
        yield from hotel_list_rows(result, filename)
    elif source == 'android_hotel_detail_snapshot':
        yield from quote_rows(result, filename)
    elif source in DETAILS:
        yield {key: value for key, value in result.items()
               if key not in {'file', 'report_file', 'limitations', 'raw_hash', 'source'}}
    elif source in COLLECTIONS:
        items = result.get(COLLECTIONS[source])
        if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
            raise ValueError('该任务的列表数据格式无效')
        context = {key: result[key] for key in ('city', 'query', 'captured_at', 'reason') if key in result}
        for item in items:
            yield {**context, **item}


def cell(value):
    if isinstance(value, (list, dict)):
        value = json.dumps(value, ensure_ascii=False, separators=(',', ':'))
    return csv_cell('' if value is None else str(value))


def is_ai_summary(result):
    return (result.get('source') == 'ctrip_android_ui' and result.get('generated_by_ai') is True
            and result.get('kind') == 'hotel' and isinstance(result.get('sections'), list)
            and isinstance(result.get('lead'), list))


def report_csv(folder, result):
    if is_ai_summary(result):
        data, count = summary_csv(result, same_run=bool(result.get('review_run_id')))
        if not count:
            raise ValueError('未读取到 AI 总结正文')
        return data
    if result['source_method'] == 'android_hotel_detail_batch':
        filename = f"hotel-detail-batch-{result.get('batch_id')}.json"
        with open_hotel_batch_csv(folder, filename, expected=result) as stream:
            data = stream.read()
        if len(data.splitlines()) < 2:
            raise ValueError('该批次暂无可导出的房型报价')
        return data
    rows = list(report_rows(result))
    if not rows:
        raise ValueError('该报告没有可导出的记录')
    columns = list(dict.fromkeys(key for row in rows for key in row))
    output = io.StringIO(newline='')
    writer = csv.writer(output)
    writer.writerow(map(cell, columns))
    for row in rows:
        writer.writerow(cell(row.get(key)) for key in columns)
    return output.getvalue().encode('utf-8-sig')
