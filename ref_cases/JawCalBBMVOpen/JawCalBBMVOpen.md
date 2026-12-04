# Jaw Calibration BB, MV open field

Reference cases:

`D:\MachineQA\projects\pylinac-apps\Pylinac-ImageQA\ref_cases\JawCalBBMVOpen`

That folder has three vtk_image_labeler_2d workspace files. Each workspace has a base image (the input image), five segmentations, five rects, and five points.

The base image is an MV image of the Varian Jaw Calibration Phantom with BBs attached on the face. There are five BBs:

- Top-Left (TL)
- Top-Right (TR)
- Bottom-Left (BL)
- Bottom-Right (BR)
- Center (CTR)

The source-to-phantom distance is 100 cm. The source-to-imager distance is 150 cm.

The BBs are somewhat vague. Detect the BBs and calculate:

- the distances of the four outer BBs
- the center BB offset from the image center

The five points (TL, TR, BL, BR, CTR) are manually identified reference points. Automatic detection should be close to these points.

The goal of the algorithm is to find the BB centers, the outer BB distances, and the center BB offset. The algorithm does not need to search the entire image. Search only inside the corresponding rect. For example, point TL should be anywhere within rect TL, and the same for the other BBs.

Create `config.pfcc.truebeamsh.jawcalbbmvopen.json`. Store the average of the five rects in that file, calculated from the three cases, and use those averages as the BB search rects.

Create this custom algorithm and validate it with the three cases.

Ignore the segmentations.
