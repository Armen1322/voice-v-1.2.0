
@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ==========================================
echo       Публикация обновления Voice
echo ==========================================
echo.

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

git rev-parse --is-inside-work-tree >nul 2>&1
if errorlevel 1 (
  echo Эта папка не является Git-репозиторием.
  pause
  exit /b 1
)

for /f %%B in ('git branch --show-current') do set CURRENT_BRANCH=%%B
if not "%CURRENT_BRANCH%"=="main" (
  echo Переключитесь на ветку main перед выпуском.
  pause
  exit /b 1
)

git remote get-url origin >nul 2>&1
if errorlevel 1 (
  echo Не найден remote origin.
  pause
  exit /b 1
)

git ls-remote --exit-code --tags origin "refs/tags/%TAG%" >nul 2>&1
if not errorlevel 1 (
  echo Тег %TAG% уже существует на GitHub.
  echo Для нового релиза увеличьте APP_VERSION в voicechat.py.
  pause
  exit /b 1
)

git diff --cached --quiet
if errorlevel 1 (
  echo В индексе уже есть подготовленные изменения.
  echo Сначала выполните git reset.
  pause
  exit /b 1
)

echo Удаляю старый манифест встроенного автообновления...
if exist version.json git rm -f version.json
if exist release git rm -rf release

echo Добавляю все файлы проекта...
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
  echo Ошибка отправки main. Исправьте её и запустите скрипт снова.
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
