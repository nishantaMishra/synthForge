# Synth Forge

A local image and text workspace. Processing runs on your computer; no account or API key is required.

## Install

Supports **Debian/Ubuntu x86-64 Linux**. You need internet access and at least **60 GB free disk space**. NVIDIA acceleration requires a working driver; CPU mode is much slower.

Download and extract this repository, open a terminal in its folder, and run:

```sh
bash install.sh
```

Setup downloads the dependencies and models, selects GPU or CPU mode, and opens the app. It may ask for your password to install system packages. If interrupted, rerun the same command to resume.

## Start

From the installation folder:

```sh
bash start-forge.sh
```

Open **http://127.0.0.1:8190**. Press **Ctrl+C** in the terminal to stop. Keep the installation folder in the same location.

## Use

- **Images:** upload an image, adjust settings, click **Run image**, then compare and download the result.
- **Text:** upload a `.txt`, `.md`, `.text`, or `.docx` file (up to 2 MB), click **Review text**, then click **Download review**. Word review copies include comments anchored to flagged paragraphs, with the original wording in the document body. Plain text and Markdown give you a `.txt` report with excerpts and suggestions. Desklib scores the source text.
- **PDFs:** in **Text files**, upload an unsigned, unencrypted PDF with selectable text (up to 25 MB and 300 pages). Click **Revise PDF**, then **Download PDF**. Synth Forge applies eligible revisions in place and shows Desklib's estimates for the original and downloaded text. It retains the original wording if the revised text scores higher. The export removes embedded C2PA Content Credentials even when the wording stays the same. A 0% wording-change limit runs the export without revising text. Image-only scans need a text layer before upload.

For an existing installation, add PDF support with `bash install.sh --pdf-only`.

Ollama uses GPU acceleration when available for writing review. Set `SYNTH_TEXT_NUM_GPU=0` for CPU-only review. Desklib scoring runs on CPU.

Image outputs are saved in `ComfyUI/output/`; text files are saved in `data/text/`.
