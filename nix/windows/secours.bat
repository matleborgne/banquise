@echo off
set GSK_RENDERER=cairo
set GDK_DISABLE=gl,vulkan,d3d11,d3d12
start "" "%~dp0Banquise.exe" %*
