@echo off
REM Builds a single-file Windows program:  dist\MWDatabaseFiller.exe
REM Keep the "config" folder NEXT TO the .exe - the logic rules, settings and your changes live there.
python -m pip install -r requirements.txt
pyinstaller --noconsole --onefile --name MWDatabaseFiller --add-data "assets;assets" --hidden-import lxml._elementpath main.py
if not exist dist\config mkdir dist\config
xcopy /E /I /Y config dist\config
echo.
echo Done. Copy the whole "dist" folder to the user's PC.
pause
