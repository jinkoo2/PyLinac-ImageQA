# Jaw Calibration BB, MV 10x10 field (Light Field / Radiation Field Congruence)

Reference cases:

`D:\MachineQA\projects\pylinac-apps\Pylinac-ImageQA\ref_cases\JawCalBBMV10x10`

That folder has three vtk_image_labeler_2d workspace files (case1, case2, case3). Each workspace has a base image (the input image), one segmentation (CTR), one rect (CTR), and one point (CTR).

The base image is an MV image (640 x 640, 0.448 mm pixels at the phantom plane) of the Varian Jaw Calibration Phantom with a 10 x 10 cm radiation field. The phantom's center BB (CTR) is set up on the light-field crosshair, so the BB marks the light field center. The image is inverted: the field is darker than the background.

The source-to-phantom distance is 100 cm. The source-to-imager distance is 150 cm. Pixel spacing in the workspaces is already scaled to the phantom plane.

The CTR point is a manually identified reference point. Automatic detection should be close to it.

## Orientation

Coordinates are in mm, x along the columns and y along the rows, with row 0 first. Row 0 is the gantry side (the head side for a head-first supine patient), and images are displayed with row 0 on top.

| Jaw | Image side |
|---|---|
| X1 | smaller x (left) |
| X2 | larger x (right) |
| Y1 | larger y (bottom) |
| Y2 (Gantry) | smaller y (top, row 0) |

This mapping is set by `jaw_sides` in the config.

## Algorithm

1. Register the image to the baseline case (`config.pfcc.truebeamsh.jawcalbbmv10x10.json.data/baseline_case.json`) with the same rigid registration as JawCalBBMVOpen. The similarity is the normalized cross-correlation over the baseline's REG segmentation. Both images are high-pass filtered first (3 mm Gaussian), so the dose gradient and field edges do not drive the match.
2. Transfer the baseline CTR point onto the image with that transform.
3. Detect the radiation field edges at 50 % (half max) on profiles through CTR along x and along y, each averaged over a 5 mm wide band.
4. Report:
   - the distance from CTR to each jaw edge (X1, X2, Y1, Y2), compared with 50 mm (half the 100 mm field)
   - the field size and the field center offset from CTR
   - the center BB offset from the image center, as in JawCalBBMVOpen

Pass/fail: each jaw distance within 50 ± 2 mm (`jaw_tolerance_mm`), and the center BB offset within 2 mm (`center_tolerance_mm`).

## Validation (ImageQA 0.1.5)

| Case | CTR found (x, y) | CTR vs manual point | X1 | X2 | Y1 | Y2 (Gantry) | Field size (x × y) | Center BB offset | Result |
|---|---|---|---|---|---|---|---|---|---|
| case1 | (143.62, 142.88) | 0.16 | 50.43 | 49.11 | 48.94 | 49.51 | 99.53 × 98.45 | 0.55 | PASS |
| case2 | (143.61, 142.97) | 0.43 | 49.99 | 49.52 | 49.06 | 49.31 | 99.51 × 98.38 | 0.51 | PASS |
| case3 | (143.54, 142.96) | 0.60 | 49.95 | 49.56 | 49.14 | 49.30 | 99.51 × 98.44 | 0.44 | PASS |

All values in mm. case1 is the same image as the baseline case. Tests: `tests/test_jawcalbbmv10x10.py`.
