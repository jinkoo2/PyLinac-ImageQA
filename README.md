# Pylinac-ImageQA

Image QA window for pylinac phantoms. The layout follows CTQA-CatPhan: a navy heading, a gray toolbar, and one tab per case.

Import Case is the first toolbar button, before Open Case.

1. Select an input folder.
2. Select a 2D or 3D image from the parsed list.
3. Machine comes from DICOM `StationName` or `DeviceSerialNumber`. Site comes from that machine. Performed by is `OperatorsName`. Date is the acquisition, series, or study date.
4. Run Analysis on the case tab copies the DICOM files into the output folder and runs the matching pylinac phantom.
5. Push to Server is on the case tab. It is not connected yet.

Open Case lists previous cases under the output folder, including folders already written by the older pylinac GUI.

```powershell
cd D:\MachineQA\projects\pylinac-apps\Pylinac-ImageQA
python -m pip install -e ".[dev]"
python -m pylinac_imageqa
python -m pylinac_imageqa --mode service
```

`--mode gui` is the window. `--mode service` watches each machine whose Watch switch is on. It imports new case folders from that machine's import folder, runs analysis only for the machine and phantom combinations checked on Settings → Service, pushes the result to DocuForms, and emails `result.pdf` to users who listed that machine under User Settings → My Machines. Folders already present the first time the watcher starts are not processed. Set the SMTP host on Settings → Service before mail can be sent. On that tab, Install Watcher as Service registers the watcher with NSSM so it starts with Windows. Run the app as Administrator for the install, and choose a Windows account that can read the import shares.

Use the `pylinac-apps` environment so pylinac itself is already installed. Copy `settings.sample.json` to `settings.json` to change the output folder, institution, or machine serials and station names. If `settings.json` is missing, the sample values are used.

A 3D series selects CatPhan when CatPhan is the only 3D phantom. A 2D series selects QCkV, QC3, FC2MV, Leeds TOR, or Las Vegas when the series description contains that name. Otherwise choose the phantom on the case tab before Run Analysis.

Phantom modules and `config.{site}.{device}.{phantom}.json` files are in this project.

How each phantom is analyzed, including the custom JawCalBBMVOpen, JawCalBBkV and JawCalBBMV10x10 algorithms, is described in [ALGORITHMS.md](ALGORITHMS.md).

## CI / CD

GitHub Actions runs tests on Linux, Windows, and macOS for every push and pull request (`.github/workflows/ci.yml`).

Pushing a version tag builds desktop apps and a Python package, then attaches them to a GitHub Release (`.github/workflows/release.yml`). The tag must match `vMAJOR.MINOR.PATCH`. Each release includes:

- `PylinacImageQA-<version>-windows-x64.exe`
- `PylinacImageQA-<version>-linux-x64`
- `PylinacImageQA-<version>-macos-arm64`
- `pylinac_imageqa-<version>-py3-none-any.whl` and the source tarball

Actions → Release → Run workflow builds the same artifacts without creating a GitHub Release. `v0.1.1` was pushed before this workflow existed, so the next tag is what publishes the binaries.
