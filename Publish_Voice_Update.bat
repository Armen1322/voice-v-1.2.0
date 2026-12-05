@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ==========================================
echo       Публикация обновления Voice
echo ==========================================
echo.

git rev-parse --is-inside-work-tree >nul 2>&1
if errorlevel 1 (
  echo Эта папка не является Git-репозиторием.
  echo Сначала клонируйте репозиторий с GitHub.
  pause
  exit /b 1
)

for /f %%B in ('git branch --show-current') do set CURRENT_BRANCH=%%B
if not "%CURRENT_BRANCH%"=="main" (
  echo Вы на ветке %CURRENT_BRANCH%.
  echo Переключитесь на main перед выпуском.
  pause
  exit /b 1
)

git remote get-url origin >nul 2>&1
if errorlevel 1 (
  echo Не найден remote origin.
  pause
  exit /b 1
)

set "DIRTY="
for /f "delims=" %%S in ('git status --porcelain') do set "DIRTY=1"
if defined DIRTY (
  echo В папке есть незакоммиченные изменения.
  echo Сохраните их или скопируйте проект в резервную папку.
  echo Публикация остановлена, файлы не изменены.
  pause
  exit /b 1
)

echo Синхронизирую проект с GitHub main...
git pull --ff-only origin main
if errorlevel 1 (
  echo Не удалось безопасно обновить main.
  echo Проверьте подключение и состояние Git.
  pause
  exit /b 1
)

for /f "tokens=2 delims== " %%V in ('findstr /r /c:"^APP_VERSION" voicechat.py') do set "VERSION=%%~V"
if "%VERSION%"=="" (
  echo Не удалось прочитать APP_VERSION из voicechat.py
  pause
  exit /b 1
)

set TAG=v%VERSION%
echo Версия: %VERSION%
echo Тег: %TAG%
echo.

git ls-remote --exit-code --tags origin "refs/tags/%TAG%" >nul 2>&1
if not errorlevel 1 (
  echo Тег %TAG% уже существует на GitHub.
  echo Для нового релиза увеличьте APP_VERSION в voicechat.py.
  pause
  exit /b 1
)

echo Добавляю файлы проекта...
git add -A
if errorlevel 1 (
  echo Не удалось добавить файлы.
  pause
  exit /b 1
)

git diff --cached --quiet
if errorlevel 1 (
  git commit -m "Prepare Voice %VERSION%"
  if errorlevel 1 (
    echo Не удалось создать commit.
    pause
    exit /b 1
  )
)

echo Отправляю main на GitHub...
git push origin main
if errorlevel 1 (
  echo Ошибка отправки main.
  pause
  exit /b 1
)

echo Создаю тег %TAG%...
git tag -d "%TAG%" >nul 2>&1
git tag "%TAG%"
if errorlevel 1 (
  echo Не удалось создать тег.
  pause
  exit /b 1
)

git push origin "%TAG%"
if errorlevel 1 (
  echo Не удалось отправить тег. Тег локально сохранён.
  pause
  exit /b 1
)

echo.
echo Готово! GitHub Actions собирает Voice %VERSION%.
echo Откройте GitHub - Actions и дождитесь зелёной галочки.
echo После этого новый релиз появится в Releases.
pause
