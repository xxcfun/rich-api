"""Refresh official records without silently changing any previously pinned draw."""
import argparse
import csv
import datetime as dt
import io
import json
from pathlib import Path
import subprocess

URL = "https://www.cwl.gov.cn/cwl_admin/front/cwlkj/search/kjxx/findDrawNotice?name=ssq&issueCount=4000&pageNo=1&pageSize=4000&systemType=PC"
TARGET = Path(__file__).resolve().parents[1] / 'src/data/ssq.csv'
HEADER = 'issue,date,red1,red2,red3,red4,red5,red6,blueBall'


def validate(records):
    previous = None
    for issue, row in sorted(records.items()):
        date = dt.date.fromisoformat(row[0])
        red = list(map(int, row[1:7]))
        if (len(row) != 8 or len(issue) != 7 or not issue.isdigit() or
                date.year != int(issue[:4]) or len(set(red)) != 6 or
                sorted(red) != red or not 1 <= red[0] <= red[-1] <= 33 or
                not 1 <= int(row[7]) <= 16):
            raise ValueError(issue)
        if previous:
            last, day = previous
            if date <= day or (date.year == day.year and int(issue) != int(last)+1) or (
                    date.year != day.year and (date.year != day.year+1 or not issue.endswith('001'))):
                raise ValueError(f'gap or date conflict {last} → {issue}')
        elif issue != '2003001':
            raise ValueError('missing start')
        previous = issue, date


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--official', type=Path, help='offline response for reproducibility')
    args = parser.parse_args()
    raw = args.official.read_bytes() if args.official else subprocess.check_output(
        ['curl', '-fsSL', '--max-time', '120', URL])
    data = json.loads(raw)
    if data['state'] != 0 or not data['result'] or len(data['result']) != int(data['total']):
        raise ValueError('incomplete official response')
    with TARGET.open() as f:
        reader = csv.reader(f)
        if next(reader) != HEADER.split(','):
            raise ValueError('schema')
        records = {}
        for issue, *fields in reader:
            if issue in records:
                raise ValueError(issue)
            records[issue] = fields
    seen = set()
    for item in data['result']:
        issue = item['code']
        fields = [item['date'][:10], *item['red'].split(','), item['blue']]
        if item['name'] != '双色球' or issue in seen or records.get(issue, fields) != fields:
            raise ValueError(f'duplicate or conflict {issue}')
        seen.add(issue)
        records[issue] = fields
    if any(i not in seen for i in records if i >= '2013001'):
        raise ValueError('official coverage regressed')
    validate(records)
    buf = io.StringIO()
    buf.write(HEADER + '\n')
    csv.writer(buf, lineterminator='\n').writerows([i, *records[i]] for i in sorted(records))
    temp = TARGET.with_suffix('.tmp')
    temp.write_text(buf.getvalue())
    temp.replace(TARGET)
    print(len(records), min(records), max(records), records[max(records)][0], 'official', len(seen))


if __name__ == '__main__':
    main()
