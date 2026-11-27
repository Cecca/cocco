# Pair sum

You are given a list of `n` integers `a[1] … a[n]` and a target `t`. Find two
**different positions** `i < j` such that `a[i] + a[j] = t`.

## Input

The first line holds two integers, `n` and `t`. The second line holds the `n`
integers `a[1] … a[n]`, separated by single spaces.

| Value  | Range                           |
|--------|---------------------------------|
| `n`    | 2 ≤ n ≤ 200 000                 |
| `a[i]` | −10⁹ ≤ a[i] ≤ 10⁹               |
| `t`    | −2·10⁹ ≤ t ≤ 2·10⁹              |

## Output

Print one line with the two positions `i` and `j` (counting from 1, with
`i < j`), separated by a space. If several pairs work, print **any one of
them**. If no pair works, print `-1`.

## Examples

Input:

```
5 9
2 7 11 15 7
```

Output (`1 5` is accepted too, since `a[5]` is also 7):

```
1 2
```

Input:

```
3 100
1 2 3
```

Output:

```
-1
```

## Scoring

Each test case is worth 1 point. A solution that tries every pair is correct,
but too slow for the largest tests.
