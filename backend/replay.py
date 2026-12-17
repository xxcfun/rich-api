"""Fit the production predictors on the supplied historical prefix only."""
import json
import sys
from backend.train import zone


def predict(game, prior):
    dlt = game == 'dlt'
    front = zone(prior, 35 if dlt else 33, 5 if dlt else 6, True)['results']
    back = zone(prior, 12 if dlt else 16, 2 if dlt else 1, False)['results']
    return [dict(name=f['name'], front=f['picks'], back=b['picks'])
            for f, b in zip(front, back)]


if __name__ == '__main__':
    print(json.dumps(predict(*json.load(sys.stdin))))
