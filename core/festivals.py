"""香港天文台公历与农历对照表，2025–2036 年的节日日期（非放假安排）。
https://www.hko.gov.hk/tc/gts/time/conversion.htm
"""
from datetime import date, timedelta
import re

MOVABLE = ("春节", "清明节", "端午节", "七夕", "中秋节", "重阳节")
DATES = {
    2025: ('01-29', '04-04', '05-31', '08-29', '10-06', '10-29'),
    2026: ('02-17', '04-05', '06-19', '08-19', '09-25', '10-18'),
    2027: ('02-06', '04-05', '06-09', '08-08', '09-15', '10-08'),
    2028: ('01-26', '04-04', '05-28', '08-26', '10-03', '10-26'),
    2029: ('02-13', '04-04', '06-16', '08-16', '09-22', '10-16'),
    2030: ('02-03', '04-05', '06-05', '08-05', '09-12', '10-05'),
    2031: ('01-23', '04-05', '06-24', '08-24', '10-01', '10-24'),
    2032: ('02-11', '04-04', '06-12', '08-12', '09-19', '10-12'),
    2033: ('01-31', '04-04', '06-01', '08-01', '09-08', '10-01'),
    2034: ('02-19', '04-05', '06-20', '08-20', '09-27', '10-20'),
    2035: ('02-08', '04-05', '06-10', '08-10', '09-16', '10-09'),
    2036: ('01-28', '04-04', '05-30', '08-28', '10-04', '10-27'),
}

FIXED = {"01-01":"元旦", "02-14":"情人节", "03-08":"妇女节", "05-01":"劳动节",
         "05-04":"青年节", "06-01":"儿童节", "07-01":"建党节", "08-01":"建军节",
         "09-10":"教师节", "10-01":"国庆节", "12-25":"圣诞节"}


def countdown(today, custom=(), query=""):
    upcoming = {}

    def add(name, day):
        if day >= today and (not query or query in name):
            upcoming[name] = min(day, upcoming.get(name, day))

    for year in range(today.year, today.year + 5):
        for md, label in FIXED.items():
            add(label, date.fromisoformat(f"{year}-{md}"))
        for label, md in zip(MOVABLE, DATES.get(year, ())):
            d = date.fromisoformat(f"{year}-{md}")
            add(label, d)
            if label == "春节":
                add("除夕", d - timedelta(days=1))
                add("元宵节", d + timedelta(days=14))
        for line in (custom or [])[:60]:
            m = re.fullmatch(r"(?:(\d{4})-)?(\d\d-\d\d)\s+([^\[\]\r\n]{1,30})", str(line).strip())
            if m:
                try:
                    add(m[3], date.fromisoformat(f"{m[1] or year}-{m[2]}"))
                except ValueError:
                    continue
    lines = ["📅 节日倒计时 · " + today.isoformat()]
    for name, d in sorted(upcoming.items(), key=lambda item:item[1])[:3]:
        days = (d-today).days
        lines.append(f"{name}　{d.isoformat()}　" + (f"还有 {days} 天" if days else "就是今天！"))
    if not upcoming:
        lines.append("未找到该节日或日期已过。自定义日期示例：06-15 建群纪念日。")
    if today.year >= max(DATES):
        lines.append("农历节日数据截至 2036 年，之后只显示公历和自定义日期。")
    return "\n".join(lines)
