# Pylinac-ImageQA Algorithms

This file describes how each phantom is analyzed. CatPhan, QCkV, QC3, FC2MV, Leeds TOR and Las Vegas use pylinac. JawCalBBMVOpen, JawCalBBkV and JawCalBBMV10x10 are custom algorithms in this project.

## Common conventions

### Configs

Each analysis reads `config.{site}.{device}.{phantom}.json` (all lower case) from the `ConfigFolder` in `settings.json`, or from `pylinac_imageqa/configs` when that is not set. `analysis_params` holds the analysis settings and `publish_pdf_params` the PDF report settings. A phantom that needs a baseline case keeps it in the config's `.data` folder (for example `config.pfcc.truebeamsh.jawcalbbmvopen.json.data/baseline_case.json`). The baseline case is an Image Labeler 2D (vtk_image_labeler_2d) workspace.

### Coordinates and orientation (custom phantoms)

- Positions are in mm: x along the columns, y along the rows, with row 0 first. Pixel (0, 0) is at (0, 0) mm.
- Row 0 is the gantry side, which is the head side for a head-first supine patient. Result images and Image Labeler 2D show row 0 on top: head up, feet down. Larger y is further down the image.
- The image center is the center of the pixel grid: ((columns - 1) / 2 × spacing, (rows - 1) / 2 × spacing).

### Pixel spacing of MV and kV images (custom phantoms)

RT images store `ImagePlanePixelSpacing` at the imager. It is scaled to the phantom plane by SAD / SID:
- SAD comes from `RadiationMachineSAD`, or `spd_mm` when the tag is missing.
- SID comes from `RTImageSID` or `DistanceSourceToDetector`, or `sid_mm` when both are missing.

When there is no imager spacing, `PixelSpacing` is used as given. All distances are then measured in the phantom plane, so no further magnification correction is applied.

## Pylinac phantoms

These modules load the image or series with the pylinac class and call `analyze(**analysis_params)`. They then save pylinac's report and images, plus `result.json`.

| Phantom | pylinac class | Input |
|---|---|---|
| CatPhan | `CatPhan503`, `CatPhan504`, `CatPhan600` or `CatPhan604`, set by `catphan_model` in the config | CT series folder |
| QCkV | `StandardImagingQCkV` | 2D image |
| QC3 | `StandardImagingQC3` | 2D image |
| FC2MV | `StandardImagingFC2` | 2D image |
| Leeds TOR | `LeedsTOR` | 2D image |
| Las Vegas | `LasVegas` | 2D image |

See the pylinac documentation for the algorithms themselves.

Pass/fail for Las Vegas and Leeds TOR is added by this project. Each value in the config's `pass_fail` section is a minimum, and higher values pass. The default minimums come from 53 TrueBeamSH cases of each phantom.

| Check | Las Vegas | Leeds TOR |
|---|---|---|
| Median contrast | ≥ 0.1 | ≥ 0.04 |
| Median CNR | ≥ 25 | ≥ 11 |
| Low-contrast ROIs seen | ≥ 15 | ≥ 18 |
| Integral uniformity (%) | ≥ 87 | ≥ 98 |
| Relative MTF 50% (lp/mm) | — | ≥ 1.05 |

## Baseline registration (shared by all JawCal phantoms)

Each new image is registered to the baseline case image with a rigid transform: a rotation about the image center plus a translation.

1. **ROI.** The similarity counts only the pixels of the baseline's `REG` segmentation. Without a REG layer, the central 4 cm square is used.
2. **Template.** The baseline image is sampled on a square patch centered on the image center. The patch is just large enough to hold the ROI at any rotation, and its half-size is a whole number of pixels. A half-pixel grid offset was found to bias the angle search.
3. **Search.** The current image is sampled on the same grid with a 20 mm margin.
4. **Similarity.** Masked normalized cross-correlation (NCC), computed with FFTs for every translation at once:
   - the template minus its ROI mean, weighted by the ROI, correlated with the search image
   - divided by the template norm and by the local standard deviation of the search image under the ROI
5. **Angle.** A coarse search over −5° to +5° in 0.5° steps, then a fine search ±0.4° around the best angle in 0.05° steps. At each angle the template and its ROI are rotated together.
6. **Translation.** At the best angle, the NCC peak is refined to sub-pixel accuracy with a parabola along each axis.
7. **Range check.** If the translation reaches the edge of the 20 mm margin, the analysis stops with an error.
8. **High-pass (JawCalBBMV10x10 only).** Both images have a 3 mm Gaussian-smoothed copy subtracted first. This keeps the field edges and in-field dose gradients from pulling the match off: without it, two of the three 10×10 reference cases registered about 20 mm off.

Baseline points are carried onto the current image with the same transform, about the image centers.

## JawCalBBMVOpen: MV image geometry check

Phantom: the Varian Jaw Calibration Phantom with five BBs, imaged with an open MV field. The BBs are TL, TR, BL, BR (the corners of a 20 cm square) and CTR (center). Corner names follow the head-up display: TL and TR are on the gantry side.

### Baseline case

The baseline case holds:
- the image
- the five BB points (TL, TR, BL, BR, CTR)
- a `REG` segmentation around the central BBs, used for the rigid registration
- one segmentation per BB, named like the point: a disc about 14 mm across, 18 mm for CTR

### Steps

1. **Rigid fusion.** Register to the baseline with the REG ROI (see above).
2. **Per-BB refinement.** A rigid transform keeps every distance between the baseline BBs, so on its own it can never show a change in a side length. Each BB is therefore refined separately:
   - The current image is resampled onto the baseline pixel grid around that BB's segmentation, through the rigid transform, with `local_search_mm` (default 4 mm) of margin on each side.
   - A translation-only masked NCC over that BB's segmentation pixels finds the best shift, with a sub-pixel parabolic peak. Rotation is left to the rigid fusion, since the ROI is small.
   - The baseline point moves by that shift and is carried onto the current image with the rigid transform.
   - A BB without its own segmentation keeps its rigid position.
   - If a shift reaches the search limit, the analysis stops with an error.
3. **Measurements:**
   - the four sides TL–TR, TR–BR, BR–BL and BL–TL, compared with `nominal_side_mm` (200)
   - the diagonals TL–BR and TR–BL, compared with 200√2 (reported only)
   - the center BB offset: CTR minus the image center, in x, in y and as a magnitude
4. **Pass/fail:** each side within ±`side_tolerance_mm` (2 mm) of nominal, and the center offset magnitude ≤ `center_tolerance_mm` (2 mm).

The report lists each BB's adjustment from the rigid fusion and its NCC.

The result is relative to the baseline: each side length is the baseline's clicked distance plus how far each BB moved relative to the baseline. So the accuracy of the baseline points carries into every side length.

Reference cases and validation: `ref_cases/JawCalBBMVOpen/JawCalBBMVOpen.md`, `tests/test_jawcalbbmvopen.py`.

## JawCalBBkV: kV image geometry check

Same phantom and the same algorithm as JawCalBBMVOpen, on a kV image (`pylinac_imageqa/phantoms/jawcalbbkv.py` calls the JawCalBBMVOpen code with its own settings). The differences:

- The outer BBs form a 10 cm square: `nominal_side_mm` is 100, with ±2 mm (`side_tolerance_mm`).
- Only the corner BBs (TL, TR, BL, BR) get the per-BB translation adjustment. CTR keeps its position from the rigid fusion.
- The center BB offset from the image center has the same check: at most 2 mm (`center_tolerance_mm`).
- The baseline case is in `config.pfcc.truebeamsh.jawcalbbkv.json.data`. Its image may be stored with 32-bit pixels.

A metal wire lying over a BB lowers that BB's NCC (about 0.44 instead of 0.96 on the reference wire case) without moving the match: the BB is still found within 0.12 mm of the manual point.

Reference cases and validation: `ref_cases/JawCalBBkV/JawCalBBkV.md`, `tests/test_jawcalbbkv.py`.

## JawCalBBMV10x10: light field / radiation field congruence

Phantom: the same jaw calibration phantom, with its center BB (CTR) set on the light-field crosshair, imaged with a 10 × 10 cm MV field. CTR marks the light-field center, and the image shows the radiation field.

### Baseline case

The baseline case holds the image, the CTR point, and a `REG` segmentation.

### Steps

1. **CTR.** Register to the baseline with the REG ROI and the 3 mm high-pass (see above), and carry the baseline CTR onto the image.
2. **Profiles.** Take profiles through CTR along x and along y, each averaged over a band 5 mm wide (±2.5 mm) perpendicular to the profile.
3. **Field edges at half max** (`edge_level` 0.5):
   - The profile is turned into a signal that is high inside the field. MV portal images are often inverted, with the field darker, so the profile is negated when the center is darker than the background.
   - Plateau: the median of the signal within 0.5 × half the nominal field of CTR.
   - Background: the 5th percentile of the signal beyond 1.3 × half the nominal field.
   - Threshold: background + 0.5 × (plateau − background).
   - Walking outward from CTR in each direction, the edge is the first crossing below the threshold, linearly interpolated between the two pixels around it.
4. **Jaws.** Each edge is assigned to a jaw by `jaw_sides`. The default is X1 −x (left), X2 +x (right), Y1 +y (bottom) and Y2 −y (top, gantry). Y2 is labeled "Y2 (Gantry)" in images, reports and forms.
5. **Measurements:**
   - the distance from CTR to each jaw edge, compared with half of `field_size_mm` (50)
   - the field size in x and y, and the field center relative to CTR
   - the center BB offset from the image center, as in JawCalBBMVOpen
6. **Pass/fail:** each jaw distance within ±`jaw_tolerance_mm` (2 mm) of 50 mm, and the center offset magnitude ≤ `center_tolerance_mm` (2 mm).

Reference cases and validation: `ref_cases/JawCalBBMV10x10/JawCalBBMV10x10.md`, `tests/test_jawcalbbmv10x10.py`.

## Outputs of the custom phantoms

Each custom analysis writes:
- `result.txt` and `result.pdf` (the text report and the result image)
- `result.json` (all measured values)
- a row appended to the phantom's results CSV
- `analyzed_image.png`, the result image: the image is contrast-equalized for display only, and all measurements use the raw pixels

View Image opens the result in Image Labeler 2D with the detected points (and, for 10×10, the field edges and field rectangle). View Baseline Case opens the baseline workspace.

Push to DocuForms fills a form titled `ImageQA {SITE} {DEVICE} {phantom title}`, with the measured value, expected value, difference and PASS/FAIL for each check.
