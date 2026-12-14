@echo off
rem Abre o Sistema de Visao com o Python instalado (sem janela de terminal).
cd /d "%~dp0"
start "" pythonw "%~dp0main.py"
