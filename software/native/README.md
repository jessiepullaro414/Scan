# ohs_native: compiled parts of the engine (Rust)

Optional. With it, some steps of the engine run compiled and without Python's lock, so its threads no longer wait
for each other. Without it the engine runs its Python code and gives the same numbers: every function here must
match the Python function it stands in for bit for bit, and `tests/test_native.py` holds them against each other.

What is in it so far: the laser line extraction (`ohs/vision/laser.py`) except the response filter (OpenCV): the
adaptive floor, the ridge candidates of each row, their sub-pixel centres, the linking into tracks, the checks of the
segments, the fit along each line, the trimming (`axis_tail`), and the crossing of the two families (`cross_stage`).
Two places hand a step back to Python where the numbers cannot be promised: the along-line fit with a window of more
than 15 taps (NumPy's `np.convolve` sums those in blocks), and a crossing query that depends on the order of scipy's
`cKDTree` (two points equally near).

## Build

Needs Rust (https://rustup.rs). On Windows without Visual Studio's build tools, use the GNU toolchain:
`rustup default stable-x86_64-pc-windows-gnu`.

```
cd software/native
cargo build --release
```

Then copy the library next to the `ohs` folder, under the name Python looks for:

- Windows: `copy target\release\ohs_native.dll ..\ohs_native.pyd`
- Linux: `cp target/release/libohs_native.so ../ohs_native.so`
- macOS: `cp target/release/libohs_native.dylib ../ohs_native.so`

Or build a wheel and install it: `pip install maturin`, then `maturin build --release` here and
`pip install target/wheels/ohs_native-*.whl`.

`OHS_NATIVE=0` in the environment switches the module off.

## Adding a function

1. Keep the Python function: it is the reference and what runs without this module.
2. Do the same operations in the same order with the same number types (a `float32` sum is not a `float64` sum).
   Leave out what cannot be matched exactly, for example a sum whose order a library chooses.
3. Add it to `tests/test_native.py`, compared with `np.array_equal`, not with a tolerance.
