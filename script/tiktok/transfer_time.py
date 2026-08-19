from datetime import datetime, timedelta, timezone

def generate_tiktok_time_range(start_date_str: str, end_date_str: str, utc_offset_hours: int = -6):
    """
    根据本地日期和时区偏移生成 TikTok 订单 API 的 UTC 毫秒时间戳范围。

    :param start_date_str: 开始日期，格式 'YYYY-MM-DD'，如 '2026-06-03'
    :param end_date_str:   结束日期，格式 'YYYY-MM-DD'，如 '2026-06-04'
    :param utc_offset_hours: 本地时区相对于 UTC 的小时偏移，例如 UTC-6 则为 -6
    :return: [start_utc_ms_str, end_utc_ms_str] 字符串列表
    """
    # 构造本地时区
    local_tz = timezone(timedelta(hours=utc_offset_hours))

    # 解析为本地日期的 00:00:00 和 23:59:59.999
    start_local = datetime.strptime(start_date_str, "%Y-%m-%d").replace(tzinfo=local_tz)
    end_local = datetime.strptime(end_date_str, "%Y-%m-%d").replace(
        hour=23, minute=59, second=59, microsecond=999000, tzinfo=local_tz
    )

    # 转换为 UTC 时间
    start_utc = start_local.astimezone(timezone.utc)
    end_utc = end_local.astimezone(timezone.utc)

    # 转换为毫秒时间戳（整数）
    start_ms = int(start_utc.timestamp() * 1000)
    end_ms = int(end_utc.timestamp() * 1000)

    return [str(start_ms), str(end_ms)]







def format_ts(ts_str, utc_offset_hours=-6):
    """
    将秒级 UTC 时间戳字符串转换为本地日期时间字符串。
    :param ts_str: 秒级时间戳字符串，例如 "1780635068"
    :param utc_offset_hours: 时区偏移（小时），例如 -6 表示 UTC-6
    :return: 格式为 "YYYY/M/D HH:MM:SS" 的字符串
    """
    ts = int(ts_str)
    utc_time = datetime.fromtimestamp(ts, tz=timezone.utc)
    local_time = utc_time.astimezone(timezone(timedelta(hours=utc_offset_hours)))

    # 跨平台去除前导零
    y = local_time.year
    m = local_time.month
    d = local_time.day
    time_part = local_time.strftime("%H:%M:%S")
    return f"{y}/{m}/{d} {time_part}"



# 示例：生成 6/3 ~ 6/4（UTC-6 时区）的时间戳
if __name__ == "__main__":
    # 示例：假设店铺时区为 UTC-6
    print(format_ts("1780633805", utc_offset_hours=-6))  # 输出：2026/6/3 22:51:08
    # timestamps = generate_tiktok_time_range("2026-06-03", "2026-06-04", utc_offset_hours=-6)
    # print(timestamps)

 # ['1780466400000', '1780639199999']  "2026-06-03", "2026-06-04"
 # ["1780380000000", "1780639199999"]  "2026-06-02", "2026-06-04"
 # ["1780293600000", "1780639199999"]  "2026-06-01", "2026-06-04"
