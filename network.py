"""公开点评响应采集；不使用登录凭据，不绕过验证。"""
import csv
import hashlib
import json
import logging
import re
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from threading import Event
from urllib.parse import urlparse, parse_qs, unquote_plus, urlsplit, urlunsplit
from urllib.request import Request, urlopen

from layout_fingerprint import attach_layout, page_structure_fingerprint, web_family

logger = logging.getLogger(__name__)
ENDPOINT = 'https://m.ctrip.com/restapi/soa2/13444/json/getCommentCollapseList'
HEAD = {'cver': '1.0', 'lang': '01', 'sid': '8888', 'syscode': '09',
        'extension': [{'name': 'tecode', 'value': 'h5'}]}
PRIVATE_KEYS = {'clientauth', 'auth', 'token', 'accesstoken', 'refreshtoken', 'cookie',
                'authorization', 'ip', 'clientinfo', 'uid', 'userid', 'cid', 'ctok', 'xsid',
                'signature', 'trace', 'ubtdata', 'authinfo'}
# 页面正文上限；读取上限加一字节，用来区分刚好达到上限和实际被截断。
MAX_HTML_BYTES = 12_000_000
# 风控信号：平台明确拒绝的状态码，命中即整轮停手，不换号换 IP 硬刷。
BLOCKED_STATUS = frozenset({403, 429, 432, 511})
# 原文特征按小写包含判断：响应体或异常里出现这些字样就是要求人工验证或稍后再试。
BLOCKED_MARKERS = ('验证码', '人机校验', '人机验证', '请稍后再试', '访问验证', 'captcha', 'too many requests')
# 响应体里只查状态位与提示语，不扫点评正文，避免把用户评论里的「验证码」误判成风控。
BLOCKED_STATUS_FIELDS = ('code', 'status', 'http_status', 'httpStatus', 'statusCode', 'errorCode')
BLOCKED_MESSAGE_FIELDS = ('msg', 'message', 'Message', 'error', 'errorMsg', 'errmsg')


class BlockedError(ValueError):
    """已被平台拦截；命令行只给一句可照做的提示，不打印堆栈。"""

    def __init__(self, status):
        self.status = status
        super().__init__(blocked_message(status))


def status_code(value):
    # /* ===== 步骤0：取状态码；数据源：整数或数字字符串；操作：1) 只认整数 2) 其他返回 None ===== */
    if type(value) is int:
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def text_signal(value):
    # /* ===== 步骤0.1：取原文特征；数据源：异常原文或响应提示；操作：1) 小写包含判断 2) 返回命中的字样 ===== */
    if not isinstance(value, str):
        return None
    lowered = value.lower()
    return next((marker for marker in BLOCKED_MARKERS if marker.lower() in lowered), None)


def blocked_status(value):
    # /* ===== 步骤0.2：识别风控信号；数据源：异常/状态码/响应体；操作：1) 先认状态码 2) 再认验证与限流原文 ===== */
    logger.info('开始识别风控信号')
    # 0.2.1 超时、500、结构错误都不算被拦：只认平台明确拒绝的那个信号。
    if isinstance(value, Exception):
        for attr in ('code', 'status'):
            code = status_code(getattr(value, attr, None))
            if code in BLOCKED_STATUS:
                return code
        signal = text_signal(str(value))
    else:
        code = status_code(value)
        if code in BLOCKED_STATUS:
            return code
        if isinstance(value, dict):
            for field in BLOCKED_STATUS_FIELDS:
                code = status_code(value.get(field))
                if code in BLOCKED_STATUS:
                    return code
            signal = None
            for field in BLOCKED_MESSAGE_FIELDS:
                signal = text_signal(value.get(field))
                if signal:
                    break
        else:
            signal = text_signal(value)
    logger.info('风控信号识别完成：%s', signal)
    return signal


def is_blocked(value):
    # 是否被平台拦截：状态码或原文任一命中即为真。
    return blocked_status(value) is not None


def blocked_message(status):
    # /* ===== 步骤0.3：命令行提示；数据源：原始状态码或原文；操作：1) 状态码写成 HTTP N 2) 给当天停跑的做法 ===== */
    code = status_code(status)
    label = f'HTTP {code}' if code is not None else str(status or '未知信号')
    return (f'平台限流（{label}），请停止今天的采集：记录时间与页面现象后明天再试；'
            '不要换 IP 或换账号重试。')


def sanitize(value):
    # /* ===== 步骤1：清理响应；数据源：嵌套 JSON；操作：1) 删除凭据与内部标识 2) 保留公开字段 ===== */
    logger.debug('开始清理响应')
    # 1.1 不把账号令牌、精确 IP 和内部用户 ID 写入研究数据。
    if isinstance(value, dict):
        value = {k: sanitize(v) for k, v in value.items() if k.lower() not in PRIVATE_KEYS}
    elif isinstance(value, list):
        value = [sanitize(v) for v in value]
    elif isinstance(value, str) and '?' in value and (value.startswith(('https://', 'http://', '/'))):
        # 1.2 用户主页链接可能把内部标识放在查询参数中；保留其他原始参数及媒体签名。
        parts = urlsplit(value)
        query = '&'.join(part for part in parts.query.split('&')
                         if unquote_plus(part.split('=', 1)[0]).lower() != 'clientauth')
        if query != parts.query:
            value = urlunsplit((parts.scheme, parts.netloc, parts.path, query, parts.fragment))
    logger.debug('响应清理完成')
    return value


class NextData(HTMLParser):
    def __init__(self):
        super().__init__()
        self.inside = False
        self.parts = []

    def handle_starttag(self, tag, attrs):
        self.inside = tag == 'script' and dict(attrs).get('id') == '__NEXT_DATA__'

    def handle_endtag(self, tag):
        if tag == 'script':
            self.inside = False

    def handle_data(self, data):
        if self.inside:
            self.parts.append(data)


def canonical_url(url):
    # /* ===== 步骤2：核验入口；数据源：用户链接；操作：1) 限定公开详情页 2) 归一化网页地址 ===== */
    logger.info('开始核验对象链接')
    parsed = urlparse(url.strip())
    hotel_path = re.fullmatch(r'/hotels/(\d+)\.html', parsed.path) if parsed.hostname == 'hotels.ctrip.com' else None
    mobile_hotel_path = re.fullmatch(r'/html5/hotel/hoteldetail/(\d+)\.html', parsed.path) if parsed.hostname == 'm.ctrip.com' else None
    if parsed.scheme == 'https' and (hotel_path or mobile_hotel_path):
        logger.info('酒店链接核验完成')
        return 'https://hotels.ctrip.com/hotels/' + (hotel_path or mobile_hotel_path).group(1) + '.html'
    # 2.1 不允许任意地址通过这个入口访问本机或其他服务。
    if parsed.scheme != 'https' or parsed.hostname not in {'you.ctrip.com', 'gs.ctrip.com'}:
        raise ValueError('请粘贴携程 HTTPS 酒店、景点、餐厅或购物详情链接。')
    path = parsed.path.replace('/html5/you/', '/')
    path = path.replace('/foods/fooddetail/', '/food/').replace('/shops/', '/shopping/')
    if not re.fullmatch(r'/(sight|food|shopping|yougourmet/restdetail)/[a-zA-Z0-9]+/\d+\.html', path):
        raise ValueError('需要具体对象详情链接，不能使用城市列表或分享短链接。')
    logger.info('对象链接核验完成')
    return 'https://you.ctrip.com' + path


def parse_target(url, html):
    # /* ===== 步骤3：解析对象；数据源：官方页面状态；操作：1) 验证业务 ID 2) 保存对象详情 ===== */
    logger.info('开始解析对象详情')
    url = canonical_url(url)
    parser = NextData()
    parser.feed(html)
    if not parser.parts:
        raise ValueError('页面没有可用的公开对象状态，可能需要验证；已停止。')
    state = json.loads(''.join(parser.parts))['props']['pageProps']['initialState']
    # 3.1 资源类型必须来自页面，不猜测 POI ID 与业务 ID 的对应关系。
    info = state.get('poiCommentInfo') or state.get('commentInfo', {}).get('poiInfo')
    details = state.get('poiDetail') or state.get('restaurantDetail')
    if not info or not details:
        raise ValueError('该页面的点评适配尚未验证，已停止；请使用手机模式补采。')
    resource_id = int(info['resourceId'])
    route_id = int(url.rsplit('/', 1)[-1].split('.')[0])
    restaurant_poi_route = '/yougourmet/restdetail/' in url
    # 3.1.1 新餐饮链接使用POI，点评仍使用独立业务ID。
    if restaurant_poi_route:
        if (info.get('poiId') != route_id or details.get('poiId') != route_id
                or state.get('poiId') != route_id or int(info['resourceType']) != 12):
            raise ValueError('餐饮POI与详情或点评映射不一致')
    elif resource_id != route_id:
        raise ValueError('链接与响应对象 ID 不一致，拒绝混写。')
    kind = 'restaurant' if restaurant_poi_route else {'sight': 'sight', 'food': 'restaurant', 'shopping': 'shopping'}[url.split('/')[3]]
    target = {'kind': kind, 'url': url, 'resource_id': resource_id,
              'resource_type': int(info['resourceType']), 'poi_id': info.get('poiId'),
              'name': info.get('name') or details.get('poiName') or details.get('name'),
              'display_total': info.get('commentCount', details.get('commentCount')),
              'details': sanitize(details), 'comment_info': sanitize(info),
              'ai_summary': {'status': 'not_captured', 'content': None}}
    logger.info('对象详情解析完成：%s', target['name'])
    return target


def load_target(url):
    # /* ===== 步骤4：读取详情页；数据源：公开网页；操作：1) 有界请求 2) 提取结构化状态 ===== */
    logger.info('开始读取详情页')
    url = canonical_url(url)
    if '/shopping/' in url:
        business_id = int(url.rsplit('/', 1)[-1].split('.')[0])
        overview = post_json('https://m.ctrip.com/restapi/soa2/11557/SearchPoiOverview',
                             {'BusinessId': business_id, 'Scene': 'basic', 'PlateForm': 2, 'head': HEAD})
        info = overview.get('PoiOverviewInfo')
        if not info:
            raise ValueError('购物对象不存在或接口没有返回详情')
        comments = post_json('https://m.ctrip.com/restapi/soa2/11557/GetTalentNoteAndCommentList',
                             {'PoiID': info['PoiId'], 'head': HEAD})
        target = shopping_target(url, overview, comments)
        # 4.0.1 独立保留点评概览中的评分维度与页面样本；异常不覆盖已验证的主体对象。
        from shopping_snapshot import extract_shopping_review_snapshot
        try:
            target['shopping_review_overview'] = extract_shopping_review_snapshot(
                url, overview, comments, info['PoiId'], datetime.now(timezone.utc).isoformat())
            target['shopping_review_overview_status'] = 'captured'
        except (ValueError, TypeError, KeyError) as exc:
            target['shopping_review_overview_status'] = 'unavailable'
            target['shopping_review_overview_error'] = str(exc)
        logger.info('购物详情读取完成')
        return target
    # 4.1 无登录状态，不读取个人浏览器 Cookie；超过上限明确停止，不解析被截断的页面。
    with urlopen(url, timeout=30) as response:
        raw = response.read(MAX_HTML_BYTES + 1)
    if len(raw) > MAX_HTML_BYTES:
        raise ValueError('详情页超过大小限制，已停止，不能按截断内容解析')
    html = raw.decode('utf-8')
    if urlparse(url).hostname == 'hotels.ctrip.com':
        from hotel_public import parse_public_hotel
        target = parse_public_hotel(url, html)
    else:
        target = parse_target(url, html)
    logger.info('详情页读取完成')
    return target


def shopping_target(url, overview, comments):
    # /* ===== 步骤4.1：解析购物对象；数据源：官方详情及点评入口；操作：1) 核对身份 2) 留存详情 ===== */
    logger.info('开始解析购物对象')
    url = canonical_url(url)
    info = overview.get('PoiOverviewInfo') or {}
    # 4.1.1 从返回的点评链接读取业务类型，不根据 POI 类型猜测。
    query = parse_qs(urlparse(comments.get('commentDetail', {}).get('moreUrl', '')).query)
    business_id = int(url.rsplit('/', 1)[-1].split('.')[0])
    detail = comments.get('commentDetail') or {}
    status = comments.get('ResponseStatus') or {}
    zero_snapshot = (comments.get('ResultCode') == 0 and status.get('Ack') == 'Success'
                     and not status.get('Errors') and detail.get('totalCount') == 0
                     and detail.get('commentList') in (None, []) and not detail.get('moreUrl'))
    if overview.get('ResultCode') != 0 or info.get('BusinessId') != business_id or (not zero_snapshot and query.get('businessId') != [str(business_id)]):
        raise ValueError('购物对象与点评入口不匹配')
    target = {'kind': 'shopping', 'url': url, 'resource_id': business_id,
              'resource_type': None if zero_snapshot else int(query['businessType'][0]), 'poi_id': info['PoiId'],
              'name': info['PoiName'], 'display_total': info.get('CommentCount'),
              'details': sanitize(info), 'ai_summary': {'status': 'not_captured', 'content': None}}
    # 4.1.2 零点评且无入口时，只保存已返回的零点评快照，不猜业务类型。
    if zero_snapshot:
        target.update(source_method='shopping_zero_review_snapshot', display_total=0, snapshot_comments=[])
    logger.info('购物对象解析完成')
    return target


def post_json(url, payload):
    # /* ===== 步骤4.2：读取公开响应；数据源：固定服务地址；操作：1) JSON 请求 2) 有界超时 ===== */
    logger.info('开始读取公开响应')
    # 4.2.1 请求无账号凭据，失败直接交给上层报告。
    request = Request(url, data=json.dumps(payload).encode(), headers={'Content-Type': 'application/json'})
    with urlopen(request, timeout=30) as response:
        data = json.load(response)
    logger.info('公开响应读取完成')
    return data


def uses_restaurant_poi(target):
    # /* ===== 步骤1：选择餐饮通道；数据源：已校验对象映射；操作：1) 限定业务 2) 核对正整数POI ===== */
    logger.info('开始核对餐饮POI通道')
    # 1.1 抓包及公开快照保留原通道，不改变导入报告。
    poi = target.get('poi_id')
    selected = (target.get('kind') == 'restaurant' and type(poi) is int and poi > 0
                and target.get('source_method', 'public_comment_api') == 'public_comment_api')
    logger.info('餐饮POI通道核对完成：%s', selected)
    return selected


def fetch_page(target, page_index):
    # /* ===== 步骤5：请求一页点评；数据源：公开接口；操作：1) 固定排序及大小 2) 不自动绕过错误 ===== */
    logger.info('开始请求第 %s 页', page_index)
    if target.get('source_method') in {'hotel_public_html_snapshot', 'shopping_zero_review_snapshot'}:
        if page_index != 1:
            raise ValueError('公开页面样本不支持翻页')
        logger.info('读取已下载公开快照，不发起分页请求')
        return {'code': 200, 'result': {'items': target['snapshot_comments'], 'totalCount': target['display_total']}}
    # 5.1 sortType=3 原样记录；不把接口排序误称为无偏抽样。
    payload = {'arg': {'channelType': 7, 'collapseType': 1, 'commentTagId': 0,
                       'pageIndex': page_index, 'pageSize': 20, 'resourceId': target['resource_id'],
                       'resourceType': target['resource_type'], 'sortType': 3,
                       'sourceType': 1, 'starType': 0}, 'head': HEAD}
    # 5.2 使用已实测网页请求，避免旧资源通道漏掉可见折叠点评。
    if uses_restaurant_poi(target):
        payload['arg'] = {'poiId': target['poi_id'], 'sortType': 3, 'commentTagId': 0,
                          'pageIndex': page_index, 'pageSize': 10, 'sourceType': 1}
    request = Request(ENDPOINT, data=json.dumps(payload).encode(),
                      headers={'Content-Type': 'application/json'})
    with urlopen(request, timeout=30) as response:
        data = json.load(response)
    logger.info('第 %s 页请求完成', page_index)
    return data


def export_records(db, object_key, folder):
    # /* ===== 步骤6：导出研究数据；数据源：SQLite；操作：1) 嵌套字段写 JSONL 2) CSV 防公式执行 ===== */
    logger.info('开始导出点评')
    jsonl = folder / f'{object_key}.jsonl'
    csv_path = folder / f'{object_key}.csv'
    suffix = '.' + uuid.uuid4().hex + '.tmp'
    jsonl_temp = jsonl.with_name(jsonl.name + suffix)
    csv_temp = csv_path.with_name(csv_path.name + suffix)
    fields = ['commentId', 'content', 'originContent', 'translateContent', 'languageType',
              'score', 'scores', 'publishTime', 'userInfo', 'images', 'videos', 'replyContent',
              'replyInfo', 'replyCount', 'usefulCount', 'ipLocatedName', 'touristTypeDisplay',
              'resourceId', 'resourceType', 'businessId', 'businessType', 'sourceType']
    # 6.1 主文件每行保留完整的已清理响应，不丢嵌套媒体及回复。
    # 6.1.1 取回后在内存里按写入顺序排：不让 SQLite 为 ORDER BY 建临时文件，
    #       系统临时目录不可写时导出也不会失败（实测该环境会报 unable to open database file）。
    rows = sorted(db.execute('SELECT rowid, data, fetched_at FROM network_reviews WHERE object_key=?',
                             (object_key,)).fetchall(), key=lambda row: row[0])
    try:
        with jsonl_temp.open('w', encoding='utf-8') as jf, csv_temp.open('w', encoding='utf-8-sig', newline='') as cf:
            writer = csv.writer(cf)
            writer.writerow(['object_key', 'fetched_at', *fields, 'full_json'])
            for rowid, raw, fetched_at in rows:
                # 6.1.2 单行 data 解析失败仍然让导出失败（不生成残缺文件），但要说清是哪一行、
                #       哪个评论 ID，否则使用者只看到「Expecting value: line 1 column 12」无从下手。
                try:
                    data = sanitize(json.loads(raw))
                except ValueError as exc:
                    identity = db.execute('SELECT comment_id FROM network_reviews WHERE rowid=?',
                                          (rowid,)).fetchone()
                    raise ValueError(
                        f'{object_key} 的数据行无法解析（rowid={rowid}，'
                        f'comment_id={identity[0] if identity else "?"}）：{exc}。'
                        '请先修复或删除该行再重试；本次未覆盖已有导出。') from exc
                jf.write(json.dumps({'object_key': object_key, 'fetched_at': fetched_at, 'data': data}, ensure_ascii=False) + '\n')
                values = [object_key, fetched_at, *[data.get(field) for field in fields], data]
                cells = [json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else '' if v is None else str(v) for v in values]
                writer.writerow(["'" + v if v.lstrip().startswith(('=', '+', '-', '@')) else v for v in cells])
        # 6.2 临时文件全部写完才替换；被占用时旧导出仍在。
        csv_temp.replace(csv_path)
        jsonl_temp.replace(jsonl)
    finally:
        # 6.3 写入或替换失败时清掉本次临时文件，不在输出目录留下残留。
        csv_temp.unlink(missing_ok=True)
        jsonl_temp.unlink(missing_ok=True)
    logger.info('点评导出完成')
    return str(jsonl), str(csv_path)


def merge_review_fields(previous, incoming):
    # /* ===== 步骤1：补全已保存评论；数据源：同 ID 的不同观察；操作：1) 填补空字段 2) 保留冲突原值 ===== */
    logger.info('开始合并评论可补全字段')
    # 1.1 只补空值、缺失键与明确的文本或列表前缀扩展；其他冲突交给观察历史。
    def merge(old, new):
        if old is None:
            return new
        if type(old) is type(new) and old in ('', [], {}):
            return new
        if isinstance(old, dict) and isinstance(new, dict):
            result = dict(old)
            for key, value in new.items():
                result[key] = merge(old[key], value) if key in old else value
            return result
        if isinstance(old, str) and isinstance(new, str) and new.startswith(old):
            return new
        if isinstance(old, list) and isinstance(new, list) and new[:len(old)] == old:
            return new
        return old

    result = merge(previous, incoming)
    logger.info('评论可补全字段合并完成')
    return result


def save_review_observation(db, object_key, comment_id, data, fetched_at, source_method):
    # /* ===== 步骤1：留存原始观察；数据源：清洗后的单次评论；操作：1) 计算内容摘要 2) 按来源去重 ===== */
    logger.info('开始保存评论观察')
    # 1.1 摘要只用于同来源内容去重，原始观察与主记录分别保存。
    cleaned = sanitize(data)
    canonical = json.dumps(cleaned, sort_keys=True, ensure_ascii=False)
    digest = hashlib.sha256(canonical.encode('utf-8')).hexdigest()
    db.execute('INSERT OR IGNORE INTO network_review_observations VALUES (?,?,?,?,?,?)',
               (object_key, comment_id, source_method, digest, canonical, fetched_at))
    logger.info('评论观察保存完成')


def export_review_observations(db, object_key, folder):
    # /* ===== 步骤1：导出评论观察；数据源：已提交数据库；操作：1) 流式写入 2) 原子替换 ===== */
    logger.info('开始导出评论观察')
    path = folder / f'{object_key}-observations.jsonl'
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        # 1.1 独立文件保留每次不同内容与来源，避免把补全后主记录误认为单次响应。
        with temporary.open('w', encoding='utf-8') as stream:
            rows = db.execute('SELECT comment_id, source_method, data, fetched_at FROM network_review_observations WHERE object_key=? ORDER BY rowid', (object_key,))
            for identity, source, raw, fetched_at in rows:
                try:
                    payload = sanitize(json.loads(raw))
                except ValueError as exc:
                    # 1.2 观察行坏掉同样失败退出，但带上是哪个评论：否则只看到 JSON 解析器的报错位置。
                    raise ValueError(
                        f'{object_key} 的观察记录无法解析（comment_id={identity}，来源={source}）：{exc}。'
                        '请先修复或删除该行再重试；本次未覆盖已有导出。') from exc
                stream.write(json.dumps({'object_key': object_key, 'comment_id': identity, 'source_method': source,
                                         'fetched_at': fetched_at, 'data': payload},
                                        ensure_ascii=False) + '\n')
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    logger.info('评论观察导出完成')
    return str(path)


def write_report_pair(stem, pairs):
    # /* ===== 步骤1：成对提交报告；数据源：待写内容；操作：1) 全部写临时文件 2) 逐个替换 3) 失败回滚 ===== */
    logger.info('开始写入成对报告')
    # 1.1 续跑和下游会同时读 TXT 与 JSON；两份文件必须对应同一次提交，不能一新一旧。
    entries, temporaries, backups = [], [], []
    try:
        for suffix, content in pairs:
            target = stem.with_suffix(suffix)
            temporary = target.with_name(target.name + '.' + uuid.uuid4().hex + '.tmp')
            temporaries.append(temporary)
            temporary.write_text(content, encoding='utf-8')
            entries.append((target, temporary))
        # 1.2 替换前记下旧内容；第 N 份替换失败时，把已替换的写回旧版本（原本没有的删掉）。
        for target, temporary in entries:
            backups.append((target, target.read_bytes() if target.exists() else None))
            temporary.replace(target)
    except Exception:
        for target, previous in reversed(backups):
            try:
                if previous is None:
                    target.unlink(missing_ok=True)
                else:
                    target.write_bytes(previous)
            except OSError as exc:
                logger.warning('报告回滚失败：%s %s', target, exc)
        raise
    finally:
        # 1.3 成功或失败都不在输出目录留下本次临时文件。
        for temporary in temporaries:
            temporary.unlink(missing_ok=True)
    logger.info('成对报告写入完成：%s', stem.name)


def collect_network(target, output, limit=500, stop=None, emit=None, fetch=None, delay=0.8, max_pages=10000, *, refresh=False, max_new=None):
    # /* ===== 步骤7：分页持久化；数据源：指定对象；操作：1) 按服务端 ID 去重 2) 中止仍留报告 ===== */
    logger.info('开始网络采集')
    if limit < 1 or max_pages < 1:
        raise ValueError('目标条数和页数必须大于零')
    # 7.0.0 允许新增量是「这次最多能写入多少条新评论」，与读取目标 limit 相互独立：
    #       额度不足时仍按 limit 读取，靠这条上限卡住入库，不把读取目标直接改小
    #       （改小会让续采只翻到已有记录，变成空跑）。
    if max_new is not None and (type(max_new) is not int or max_new < 1):
        raise ValueError('允许新增条数必须是正整数')
    if type(refresh) is not bool:
        raise ValueError('刷新选项必须为布尔值')
    stop = stop or Event()
    emit = emit or logger.info
    fetch = fetch or (lambda index: fetch_page(target, index))
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    key = f"{target['kind']}-{target['resource_id']}"
    started = time.monotonic()
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    report = {'object_key': key, 'name': target['name'], 'source_url': target['url'],
              'source_method': 'public_restaurant_poi_api' if uses_restaurant_poi(target) else target.get('source_method', 'public_comment_api'),
              'target': limit, 'display_total': target['display_total'], 'server_counts': {},
              'complete': False, 'reason': 'capture_exhausted' if target.get('source_method') == 'app_proxy_capture' else 'page_budget_reached',
              'error': '', 'export_error': '', 'blocked': False, 'blocked_status': '',
              'pages': 0, 'count': 0, 'new_count': 0, 'read_unique': 0,
              'max_new': max_new, 'quota_limited': False,
              'jsonl': None, 'csv': None, 'observations_jsonl': None,
              'sort_type': None if target['kind'] == 'hotel' else 3,
              'page_size': target.get('page_size') if target['kind'] == 'hotel' else 10 if uses_restaurant_poi(target) else 20,
              'ai_summary_status': target.get('ai_summary', {}).get('status', 'not_captured'),
              'object_saved': False,
              'limitations': ['网页公开响应不等于 App 全量；隐藏、折叠及不同来源计数不得相加冒充总量。',
                              '首批目标条数受平台排序影响，不能保证无抽样偏差。',
                              '图片视频保留返回元数据与链接；未下载媒体文件。',
                              '主评论可合并补全字段；不同原始观察及其来源另存在观察文件。']}
    db = sqlite3.connect(output / 'network.sqlite3', timeout=30)
    # 7.0.2 系统临时目录不可写（受限环境、磁盘满、TEMP 指向已删除目录）时，SQLite 排序
    #       会因为建不了临时文件报 'unable to open database file'；本地证据库放内存即可。
    db.execute('PRAGMA temp_store = MEMORY')
    # 7.0 新餐饮通道必须实际读取目标数量，旧库累计条数不能替代通道核验。
    refresh_poi = uses_restaurant_poi(target)
    # 7.0.1 显式刷新按本次不同评论 ID 计目标，旧库已达标也要读取新来源。
    count_current_run = refresh or refresh_poi
    report['target_scope'] = 'current_run' if count_current_run else 'stored_total'
    report['refresh_requested'] = refresh
    if target['kind'] == 'restaurant':
        report['restaurant_request_revision'] = 2
    if target['kind'] in {'sight', 'restaurant', 'shopping'} and report['source_method'] != 'app_proxy_capture':
        from public_poi_profile import project_profile
        try:
            report['public_profile'] = project_profile(target, target['url'])
        except (ValueError, TypeError, KeyError, AttributeError):
            logger.warning('未能整理公开对象资料，继续点评采集', exc_info=True)
            report['public_profile_status'] = 'unavailable'
    try:
        # 7.1 保持与旧 UI 数据库隔离，禁止猜测两个来源的评论身份。
        db.execute('CREATE TABLE IF NOT EXISTS network_reviews (object_key TEXT, comment_id TEXT, data TEXT NOT NULL, fetched_at TEXT NOT NULL, PRIMARY KEY(object_key,comment_id))')
        db.execute('CREATE TABLE IF NOT EXISTS network_review_observations (object_key TEXT NOT NULL, comment_id TEXT NOT NULL, source_method TEXT NOT NULL, data_hash TEXT NOT NULL, data TEXT NOT NULL, fetched_at TEXT NOT NULL, PRIMARY KEY(object_key,comment_id,source_method,data_hash))')
        db.commit()
        before = db.execute('SELECT COUNT(*) FROM network_reviews WHERE object_key=?', (key,)).fetchone()[0]
        saved_count = before
        # 7.1.2 抓包详情单独留证，避免覆盖浏览器此前保存的完整酒店详情。
        if report['source_method'] == 'app_proxy_capture':
            object_name = f'{key}-app-capture-object.json'
        elif report['source_method'] == 'hotel_public_html_snapshot':
            object_name = f'{key}-public-object.json'
        else:
            object_name = f'{key}-object.json'
        # 7.1.3 先写唯一临时文件并替换；中断不能截断上一次对象详情。
        object_path = output / object_name
        temporary_object = object_path.with_name(object_path.name + '.' + uuid.uuid4().hex + '.tmp')
        try:
            temporary_object.write_text(json.dumps(target, ensure_ascii=False, indent=2), encoding='utf-8')
            temporary_object.replace(object_path)
            report['object_saved'] = True
        finally:
            temporary_object.unlink(missing_ok=True)
        seen = set()
        repeated = 0
        inserted = 0
        capped = False
        for index in range(1, max_pages + 1):
            if stop.is_set():
                report['reason'] = 'cancelled'
                break
            if (len(seen) if count_current_run else saved_count) >= limit:
                report['reason'] = 'public_snapshot_only' if report['source_method'] == 'hotel_public_html_snapshot' else 'target_reached'
                break
            data = fetch(index)
            # 7.1.1 浏览器等待响应期间也可能取消，不把取消误记为空页。
            if stop.is_set():
                report['reason'] = 'cancelled'
                break
            if data.get('code') != 200 or not isinstance(data.get('result'), dict):
                # 被拦响应也可能以 HTTP 200 返回一个错误 JSON：先记下信号，再按错误停止。
                report['blocked_status'] = blocked_status(data) or ''
                raise ValueError('接口返回错误、验证或未知结构，已停止；不是空数据。')
            result = data['result']
            if 'items' not in result or not isinstance(result.get('totalCount'), int) or (result['items'] is not None and not isinstance(result['items'], list)):
                raise ValueError('接口返回未知分页结构，已停止')
            # 7.1.2 未达到服务端总数却收到null无法证明没有下一页；抓包空批次允许后续批次。
            if result['items'] is None and result['totalCount'] > (len(seen) if count_current_run else saved_count) and report['source_method'] != 'app_proxy_capture':
                raise ValueError('接口评论列表为空值且已存条数低于服务端总数，已停止；不能判断数据采完')
            report['pages'] += 1
            report['server_counts'] = {k: result.get(k) for k in ('totalCount', 'totalHideCount', 'totalCollapseCount')}
            items = result['items'] or []
            if not items:
                # 离线文件还可能有后续有效批次，空批次不等于文件结束。
                if report['source_method'] == 'app_proxy_capture':
                    continue
                report['reason'] = ('public_snapshot_only' if report['source_method'] in {'hotel_public_html_snapshot', 'shopping_zero_review_snapshot'}
                                    else 'capture_exhausted' if report['source_method'] == 'app_proxy_capture' else 'empty_page')
                break
            fetched_at = datetime.now(timezone.utc).isoformat()
            old_seen = len(seen)
            # 7.2 一页事务，先校验全部 ID，再保存；避免半页无效响应污染数据。
            if any(not item.get('commentId') for item in items):
                raise ValueError('响应缺少稳定评论 ID，已停止')
            # 7.2.0 常规网页评论若明确提供资源 ID，须与当前对象一致；缺失或零值不能推断身份。
            if target['kind'] in {'sight', 'restaurant', 'shopping'}:
                for item in items:
                    resource_id = item.get('resourceId')
                    # 7.2.1 数字字符串同样具有明确身份；零值和缺失仍不能判定。
                    numeric_id = (str(resource_id) if type(resource_id) is int and resource_id > 0 else
                                  resource_id.lstrip('0') if isinstance(resource_id, str)
                                  and re.fullmatch(r'[0-9]+', resource_id) else '')
                    if numeric_id and numeric_id != str(target['resource_id']):
                        raise ValueError('评论响应包含其他对象，已停止')
            with db:
                for item in items:
                    # 7.2.3 达到本次允许的新增量就停手：剩下的条目留给下一轮，读取目标不变。
                    if max_new is not None and inserted >= max_new:
                        capped = True
                        break
                    identity = str(item['commentId'])
                    if (len(seen) if count_current_run else saved_count) >= limit:
                        break
                    seen.add(identity)
                    clean_item = sanitize(item)
                    cursor = db.execute('INSERT OR IGNORE INTO network_reviews VALUES (?,?,?,?)',
                                        (key, identity, json.dumps(clean_item, ensure_ascii=False), fetched_at))
                    saved_count += cursor.rowcount
                    inserted += cursor.rowcount
                    if not cursor.rowcount:
                        # 7.2.1 旧库尚无观察历史时先留原值；冲突字段不覆盖。
                        raw, original_time = db.execute('SELECT data, fetched_at FROM network_reviews WHERE object_key=? AND comment_id=?',
                                                        (key, identity)).fetchone()
                        previous = sanitize(json.loads(raw))
                        if not db.execute('SELECT 1 FROM network_review_observations WHERE object_key=? AND comment_id=? LIMIT 1',
                                          (key, identity)).fetchone():
                            save_review_observation(db, key, identity, previous, original_time, 'historical_unknown')
                        merged = merge_review_fields(previous, clean_item)
                        if merged != previous:
                            merged['_collector_field_merge'] = True
                            db.execute('UPDATE network_reviews SET data=? WHERE object_key=? AND comment_id=?',
                                       (json.dumps(merged, ensure_ascii=False), key, identity))
                    # 7.2.2 每种不同来源和内容单独留证，重复请求不会增加观察数。
                    save_review_observation(db, key, identity, clean_item, fetched_at, report['source_method'])
            report['read_unique'] = len(seen)
            repeated = repeated + 1 if len(seen) == old_seen else 0
            emit(f"{target['name']}：第 {index} 页，本次读取 {len(seen)} 个不同评论 ID")
            if capped:
                # 7.2.4 因当日额度停手：不是「已到目标」，如实标成 quota_limited，
                #       避免批任务把它当成完成证据，下一轮才不会空跑。
                report['quota_limited'] = True
                report['reason'] = 'quota_limited'
                break
            if report['source_method'] == 'hotel_public_html_snapshot':
                report['reason'] = 'public_snapshot_only'
                break
            if (len(seen) if count_current_run else saved_count) >= limit:
                report['reason'] = 'target_reached'
                break
            if repeated >= 3 and report['source_method'] != 'app_proxy_capture':
                report['reason'] = 'repeated_pages'
                break
            if stop.wait(delay):
                report['reason'] = 'cancelled'
                break
        report['count'] = db.execute('SELECT COUNT(*) FROM network_reviews WHERE object_key=?', (key,)).fetchone()[0]
        report['new_count'] = report['count'] - before
    except Exception as exc:
        report['reason'], report['error'] = 'error', str(exc)
        # 7.2.3 被拦（403/429/432/511 或验证提示）保留原因 error，但必须标出 blocked 与原始状态。
        signal = report['blocked_status'] or blocked_status(exc)
        report['blocked'] = signal is not None
        report['blocked_status'] = '' if signal is None else str(signal)
        report['count'] = db.execute('SELECT COUNT(*) FROM network_reviews WHERE object_key=?', (key,)).fetchone()[0]
        report['new_count'] = report['count'] - before
    finally:
        # 7.3 导出被占用时保留已提交数据库和错误报告。
        try:
            report['jsonl'], report['csv'] = export_records(db, key, output)
            report['observations_jsonl'] = export_review_observations(db, key, output)
        except (OSError, sqlite3.Error) as exc:
            # 7.3.1 SQLite 打不开临时文件也属于导出问题，不能把已入库的采集判成失败。
            report['export_error'] = str(exc)
        finally:
            db.close()
        # 7.3.1 浏览器回调可能在翻页时发现 AI 总结，以最后成功保存的对象状态为准。
        report['ai_summary_observed_status'] = target.get('ai_summary', {}).get('status', 'not_captured')
        report['ai_summary_status'] = report['ai_summary_observed_status'] if report['object_saved'] else 'not_saved'
        report['elapsed_seconds'] = round(time.monotonic() - started, 3)
        # 7.4 网页点评区结构指纹只做改版提示；算不出来也不影响已采数据。
        try:
            page = target.get('comment_info')
            # 没有独立点评区的网页（如酒店浏览器通道）退回整个页面状态。
            fingerprint = page_structure_fingerprint(page if isinstance(page, dict) else target)
        except Exception:
            fingerprint = None
            logger.warning('网页点评区结构指纹计算失败，采集结果照常保存', exc_info=True)
        attach_layout(report, web_family(target.get('kind')), fingerprint)
        (output / f'{key}-report-{stamp}.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        logger.info('网络采集结束：%s', report['reason'])
    return report
