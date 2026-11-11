@echo off
rem ComfyUI for a 4 GB card (GTX 1650): keep most of the model in system RAM, attention in small slices.
rem Copy this file into C:\ComfyUI_windows_portable\ and double-click it.
rem If clips come out black, add --force-fp32 to the end of the line below.
.\python_embeded\python.exe -s ComfyUI\main.py --windows-standalone-build --lowvram --use-split-cross-attention --preview-method none
pause
