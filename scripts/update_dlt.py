"""Refresh only the official Super Lotto archive, never replace conflicting records."""
import csv
import datetime as dt
import json
from pathlib import Path
import subprocess
import time

TARGET = Path(__file__).resolve().parents[1] / 'src/data/dlt.csv'
HEADER = 'issue,date,front1,front2,front3,front4,front5,back1,back2'.split(',')
URL = ('https://webapi.sporttery.cn/gateway/lottery/getHistoryPageListV1.qry?'
       'gameNo=85&provinceId=0&pageSize=30&isVerify=1&pageNo=')


def page(number):
    for attempt in range(3):
        try:
            raw = subprocess.check_output(['curl', '-fsSL', '--max-time', '35', URL + str(number)])
            data = json.loads(raw)
            value = data['value']
            if data['success'] and value['pageNo'] == number and value['list']:
                return value
        except (ValueError, KeyError, TypeError, subprocess.CalledProcessError):
            pass
        time.sleep(2 + attempt)
    raise ValueError(f'无法读取中国体彩网第 {number} 页')


def validate(records):
    previous = None
    for issue, fields in sorted(records.items()):
        day = dt.date.fromisoformat(fields[0])
        if len(issue) != 5 or not issue.isdigit() or issue.endswith('000') or issue[:2] != day.strftime('%y'):
            raise ValueError(issue)
        front, back = fields[1:6], fields[6:]
        for group, size, limit in [(front, 5, 35), (back, 2, 12)]:
            if (len(group) != size or group != sorted(set(group)) or
                    any(len(v) != 2 or not 1 <= int(v) <= limit for v in group)):
                raise ValueError(f'{issue} {fields}')
        if previous:
            last, date = previous
            if day <= date or not ((day.year == date.year and int(issue) == int(last)+1) or
                                   (day.year == date.year+1 and issue.endswith('001'))):
                raise ValueError(f'期号或日期异常 {last} → {issue}')
        elif issue != '07001':
            raise ValueError('缺少首期')
        previous = issue, day


def main():
    records = {}
    if TARGET.exists():
        with TARGET.open() as source:
            rows = csv.reader(source)
            if next(rows) != HEADER:
                raise ValueError('表头异常')
            for issue, *fields in rows:
                if issue in records:
                    raise ValueError(issue)
                records[issue] = fields
        validate(records)
    number, seen = 1, set()
    while True:
        batch = page(number)
        if number == 1:
            total = batch['total']
            latest = batch['list'][0]['lotteryDrawNum']
        if total != batch['total']:
            raise ValueError('分页期间历史库有变化')
        for item in batch['list']:
            issue = item['lotteryDrawNum']
            fields = [item['lotteryDrawTime'], *item['lotteryDrawResult'].split()]
            if (str(item['lotteryGameNum']) != '85' or issue in seen or
                    records.get(issue, fields) != fields):
                raise ValueError(f'彩种、期号或号码冲突 {issue}')
            seen.add(issue)
            records[issue] = fields
        if number % 10 == 0:
            print(number, len(records), total, flush=True)
        if len(records) >= total or number >= batch['pages']:
            break
        number += 1
        time.sleep(0.18)
    if len(records) != total or max(records) != latest:
        raise ValueError(f'历史覆盖异常 {len(records)} / {total}')
    validate(records)
    temp = TARGET.with_suffix('.tmp')
    with temp.open('w', newline='') as out:
        writer = csv.writer(out, lineterminator='\n')
        writer.writerow(HEADER)
        writer.writerows([i, *records[i]] for i in sorted(records))
    temp.replace(TARGET)
    print('大乐透', total, min(records), latest, records[latest][0])


if __name__ == '__main__':
    main()
