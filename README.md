# Video Transcriber

Video Transcriber is a localhost web app for turning video and audio into timestamped text. It uses Faster-Whisper with a local multilingual Base model and CPU INT8 inference. It supports MP4, MKV, MOV, WebM, MP3, WAV, and M4A. You can submit multiple files, set the source language or detect it automatically, translate speech into English, edit transcripts, and export TXT, SRT, VTT, or JSON.

All media and inference stay on the computer. Online setup downloads dependencies from PyPI and public model files from Hugging Face. Transcription requires no account, API key, subscription, or hosting.

## System requirements

- Windows x64 and 64-bit CPython 3.12. Use a supported Windows release if possible. The app was tested on Windows 10 x64.
- An x64 processor that supports CTranslate2's CPU INT8 mode. A modern browser and 8 GB of RAM are a practical starting point for the Base model. Larger models and files can use more memory.
- Allow about 1 GB of free disk space for Python, the environment, and the Base model, plus space for uploaded media and the optional offline ZIP.
- The [Microsoft Visual C++ x64 runtime](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist) if it is missing. PyAV supplies the FFmpeg libraries used by the app.

## Install with internet access

1. Install [64-bit Python 3.12](https://www.python.org/downloads/windows/) and enable the Python launcher or add Python to `PATH` during installation. If the launcher cannot find your installation, set `TRANSCRIBER_PYTHON` to the full path of its `python.exe` before running setup.
2. Extract or clone the project into a folder you can write to. Run `setup.bat`. It creates `.venv`, installs the pinned dependencies, checks CPU INT8 support, and downloads and verifies the multilingual Base model.
3. Double-click `start.bat` and open [http://127.0.0.1:8000](http://127.0.0.1:8000). Keep the launcher window open. To stop, press **Ctrl+C**, then enter **Y** if Windows displays a batch prompt.

You can rerun `setup.bat`. Matching dependencies and verified model files are reused. After setup, the application works offline. When moving the project to another path or PC, copy the source and optionally `models/` and `data/`, then recreate `.venv` at the destination by running setup.

## Install without internet access

1. Extract `VideoTranscriber-Windows-x64-offline.zip` to a writable directory. If your PC already has 64-bit Python 3.12, use that installation. Otherwise, install Python from `installers\python-3.12.10-amd64.exe`. Verify that Windows reports a valid Python Software Foundation digital signature before executing it. Python 3.12.10 is the last [Python.org Windows binary installer for the 3.12 series](https://www.python.org/downloads/release/python-31216/). It predates later 3.12 security fixes. The Microsoft runtime is a separate prerequisite if the PC lacks it.
2. In Command Prompt, run `setup.bat --offline` from the extracted directory. Setup uses the local `wheelhouse/` and verifies `models/base/` with package indexes disabled.
3. Run `start.bat` and open the address printed in the terminal.

## Doosre Windows PC par install karna

**USB se offline install**

1. Pehle PC se `dist/VideoTranscriber-Windows-x64-offline.zip` USB drive par copy karein. Doosre PC par ZIP ko kisi writable folder mein extract karein, jaise `C:\VideoTranscriber` ya `D:\VideoTranscriber`.
2. Agar doosre PC par 64-bit Python 3.12 pehle se installed hai, to wahi use karein. Warna ZIP ke `installers` folder mein `python-3.12.10-amd64.exe` ki **Properties → Digital Signatures** mein Python Software Foundation ka signature verify karke installer chalayein. Python Launcher ya **Add python.exe to PATH** option enable karein.
3. Extracted folder mein Command Prompt kholein aur `setup.bat --offline` chalayein. Ismein internet ki zaroorat nahi hai. Agar native library load na ho, upar diya gaya Visual C++ x64 runtime check karein.
4. `start.bat` double-click karein aur browser mein [http://127.0.0.1:8000](http://127.0.0.1:8000) kholein. App use karte waqt launcher window khuli rakhein.

**Internet ke saath install**

Doosre PC par project source aur 64-bit Python 3.12 install karein. Project folder mein `setup.bat` chalayein. Pehli dafa dependencies aur Base model download honge. Setup complete hone par `start.bat` chalayein. Iske baad transcription offline chalegi.

**Purani history bhi chahiye?** Pehle PC par app band karein, phir uska `data` folder doosre PC ke project folder mein copy karein. `.venv` ya `.python312` folder copy karne ki zaroorat nahi. Setup doosre PC par naya `.venv` banata hai.

## Rebuild the offline bundle

To regenerate the offline bundle on a connected Windows x64 machine, complete online setup and obtain the [official Python 3.12.10 x64 installer](https://www.python.org/downloads/release/python-31210/). Then run this command from the project folder with the actual installer location:

```powershell
.\.venv\Scripts\python.exe -B scripts\build_offline.py --installer 'C:\path\to\python-3.12.10-amd64.exe'
```

The builder verifies the installer and the model files, downloads the pinned wheels, and writes the ZIP and its SHA-256 to the terminal. The default ZIP location is `dist/`. It contains application source and installation files. Models, wheel downloads, environments, and local data are ignored by Git.

## Use and data locations

Choose your media, model, language, and output, then select **Transcribe files**. Completed results appear below the queue. Save edits before downloading. **Transcription history** lets you reopen completed jobs after a restart.

By default the model lives in `models/base/`. The database is `data/transcriber.sqlite3`, and application logs are in `data/logs/`. Temporary uploads are removed when a job finishes, fails, or is cancelled. Files you export are saved by your browser. If you want to transfer history to a new PC, stop the app first and copy the `data` directory.

Optional environment variables include `TRANSCRIBER_PORT`, `TRANSCRIBER_DATA_DIR`, `TRANSCRIBER_MODELS_DIR`, and `TRANSCRIBER_CPU_THREADS`. CPU INT8 is the default with two threads on machines with at least two logical CPUs. The launcher binds to `127.0.0.1`. Place additional compatible multilingual checkpoints in `models/tiny`, `models/small`, or `models/medium` to enable those options. Base is the model included in the offline bundle.

## Troubleshooting

| Problem | What to check |
|---|---|
| Setup can’t find a compatible Python | Verify that `py -3.12 --version` works and that the installation is Windows x64. Set `TRANSCRIBER_PYTHON` if needed. If a `.venv` came from another folder or PC, rename it and rerun setup. |
| A native library cannot load | Install or repair the [Visual C++ x64 runtime](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist), then rerun setup. |
| The Base model is missing or fails verification | Run `.\.venv\Scripts\python.exe -B scripts\download_model.py` while connected, or restore `models/base/` from the offline bundle and rerun `setup.bat --offline`. |
| The site won’t open | Keep `start.bat` running and use the URL it prints. If port 8000 is occupied, stop the other server or set `TRANSCRIBER_PORT` to a free local port. |
| PyAV reports an error about `metadata_errors` | Run `setup.bat` to restore the pinned `av==18.1.1`, which is compatible with Faster-Whisper 1.2.1. |
| Transcription failed or was interrupted | Check that the file has a readable audio track, then retry the upload. Use the job status and `data/logs/app.log` for diagnostics. |

Run the local regression tests with `.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v`.
