# Jaw Calibration BB, kV image

Reference cases:

`D:\MachineQA\projects\pylinac-apps\Pylinac-ImageQA\ref_cases\JawCalBBkV`

That folder has three vtk_image_labeler_2d workspace files (case1, case2, case2.wire). Each workspace has a base image (the input image) and five points.

The base image is a kV image (1024 x 768, about 0.2587 mm pixels at the phantom plane, 32-bit pixels) of the Varian Jaw Calibration Phantom. There are five BBs:

- Top-Left (TL)
- Top-Right (TR)
- Bottom-Left (BL)
- Bottom-Right (BR)
- Center (CTR)

The four outer BBs form a 10 x 10 cm square. TL and TR are on the gantry side (row 0), which is shown on top.

The five points are manually identified reference points. Automatic detection should be close to these points.

case2.wire has a metal wire lying on the phantom. The wire runs across the TR BB.

## Baseline case

`pylinac_imageqa/configs/config.pfcc.truebeamsh.jawcalbbkv.json.data/baseline_case.json` is a separate image (not one of the three cases). It has the five points, a REG segmentation for the rigid registration, and one segmentation per BB (TL, TR, BL, BR, CTR).

## Algorithm

Same as JawCalBBMVOpen (see `ALGORITHMS.md`):

1. Rigid registration to the baseline over its REG segmentation.
2. Translation-only adjustment of TL, TR, BL and BR over each BB's own segmentation. CTR is not adjusted.
3. The four sides compared with 100 mm (tolerance 2 mm), and the CTR offset from the image center (tolerance 2 mm).

## Validation

Detected BBs vs the manual points (mm):

| Case | TL | TR | BL | BR | CTR | Lowest NCC |
|---|---|---|---|---|---|---|
| case1 | 0.03 | 0.11 | 0.12 | 0.12 | 0.14 | 0.959 |
| case2 | 0.04 | 0.04 | 0.14 | 0.04 | 0.12 | 0.967 |
| case2.wire | 0.05 | 0.12 | 0.07 | 0.05 | 0.10 | 0.439 (TR, under the wire) |

Results (mm):

| Case | TL–TR | TR–BR | BR–BL | BL–TL | Center BB offset | Result |
|---|---|---|---|---|---|---|
| case1 | 100.09 | 100.06 | 100.17 | 100.16 | 0.17 | PASS |
| case2 | 100.01 | 99.97 | 100.07 | 100.06 | 0.21 | PASS |
| case2.wire | 100.10 | 100.06 | 100.17 | 100.16 | 0.25 | PASS |

Tests: `tests/test_jawcalbbkv.py`.
