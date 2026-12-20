# Third-party notices

This repository contains community-made integrations that call a separately installed HairDeck. It does **not** bundle HairDeck source code, model weights, or datasets.

## HairDeck

- Project: <https://github.com/hyz317/HairDeck>
- License: Apache License 2.0 (<https://github.com/hyz317/HairDeck/blob/main/LICENSE>)
- How it is used: the user installs and deploys HairDeck independently. Both plugins invoke its command-line entry points (`scripts/image_to_hair.py` and `python -m hairdeck.vrm.export`) at runtime; no upstream code is copied into this repository.
- This project is unofficial and is not affiliated with or endorsed by the HairDeck authors.

## DeepSeek Harness (DSH)

- The `dsh-hairdeck` package targets the DSH host plugin API. DSH itself is not bundled in this repository; install it separately and refer to its own license.

## Blender and VRM Add-on for Blender

- The Blender extension uses Blender's Python API (`bpy`) and its built-in glTF importer. Blender is not bundled here.
- VRM export is performed by HairDeck's own environment and its VRM Add-on for Blender installation. The add-on is not bundled in this repository.

## Test image

`test-output/` contains numeric results and a Blender-rendered preview made during validation with HairDeck's upstream demo image. The demo image itself is not redistributed here.
