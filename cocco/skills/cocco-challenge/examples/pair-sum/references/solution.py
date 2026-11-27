import sys


def main():
    data = sys.stdin.buffer.read().split()
    n, t = int(data[0]), int(data[1])
    values = data[2:2 + n]
    first_seen = {}
    for j, raw in enumerate(values, start=1):
        value = int(raw)
        i = first_seen.get(t - value)
        if i is not None:
            print(i, j)
            return
        first_seen.setdefault(value, j)
    print(-1)


main()
