"""
Check of the correlation program (run it with: make test).

Compares its results, on small biased files, with the definition of the tests applied literally to
the list of bits. No packages needed.
"""

import math
import random
import subprocess
import tempfile
from pathlib import Path

PROGRAM = Path(__file__).with_name('correlation')


def z_score(pairs):
    different = [x ^ y for x, y in pairs]
    return (2 * sum(different) - len(different)) / math.sqrt(len(different))


def autocorrelation(bits, lag):
    return z_score(list(zip(bits, bits[lag:])))


def expected(data: bytes) -> dict:
    nibbles = [n for byte in data for n in (byte & 15, byte >> 4)]
    stream = [n >> i & 1 for n in nibbles for i in (3, 2, 1, 0)]
    b = {i: [n >> (i - 1) & 1 for n in nibbles] for i in (1, 2, 3, 4)}
    results = {
        'nibbles': len(nibbles),
        'lag1_z': autocorrelation(stream, 1),
        'lag4_z': autocorrelation(stream, 4),
        'xored_z': autocorrelation([x ^ y for x, y in zip(stream, stream[4:])], 1),
    }
    results.update({f'intra_b{i}b{i + 1}_z': z_score(list(zip(b[i], b[i + 1]))) for i in (1, 2, 3)})
    results.update({f'inter_b{i}_z': autocorrelation(b[i], 1) for i in (1, 2, 3, 4)})
    results.update({f'count_{n:04b}': nibbles.count(n) for n in range(16)})
    return results


def main():
    rng = random.Random(13)
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder, 'test.bin')
        for size in (2, 3, 1000, 100_001):
            weights = [rng.uniform(0.8, 1.2) for _ in range(256)]
            path.write_bytes(bytes(rng.choices(range(256), weights, k=size)))
            output = subprocess.run([PROGRAM, path], capture_output=True, text=True, check=True).stdout
            results = {k: float(v) for k, v in (line.split('=') for line in output.splitlines())}
            reference = expected(path.read_bytes())
            assert results.keys() == reference.keys()
            for key, value in reference.items():
                assert math.isclose(results[key], value, rel_tol=1e-8, abs_tol=1e-8), (size, key, results[key], value)

        path.write_bytes(b'')
        for bad in (path, Path(folder, 'missing.bin')):
            assert subprocess.run([PROGRAM, bad], capture_output=True).returncode == 1
    print('correlation: all checks passed')


if __name__ == '__main__':
    main()
