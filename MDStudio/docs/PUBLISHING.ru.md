# Публикация MDStudio на GitHub

Репозиторий рассчитан на аккаунт `troyambo` и имя `MDStudio`. Публикуется новый открытый репозиторий, а не существующий проект.

Перед публикацией проверь MIT-лицензию: это предложенная разрешительная лицензия для собственных исходников. Если хочешь другой вариант, измени LICENSE и соответствующие упоминания до отправки. Сторонние зависимости не перелицензируются.

## 1. Первый push

Распакуй архив, открой PowerShell или терминал в папке MDStudio (там, где README.md), установи Git и [GitHub CLI](https://cli.github.com/), если их ещё нет.

```
git init -b main
git add .
git status
git diff --cached --stat
git commit -m "Initial public release of MDStudio"
gh auth login
gh repo create troyambo/MDStudio --public --source=. --remote=origin --push
```

До commit убедись, что не добавлены .venv, логи, файлы расчётов, приватные ключи и конфигурация SSH. .gitignore исключает основные виды локальных данных; незнакомые файлы всё равно проверяй вручную.

Если Git попросит настроить автора, используй свои имя и email (для приватности можно использовать GitHub noreply email из Settings → Emails). Не вводи пароль или токен в командную строку или файлы репозитория.

Без GitHub CLI: создай пустой публичный репозиторий MDStudio через https://github.com/new, не добавляя README, LICENSE или gitignore на сайте. Затем после git commit:

```
git remote add origin https://github.com/troyambo/MDStudio.git
git push -u origin main
```

## 2. Первый GitHub Release

После первого push и успешной проверки тестов в Actions:

```
git tag v0.13.1
git push origin v0.13.1
git archive --format=zip --prefix=MDStudio/ -o ../MDStudio-0.13.1-Windows.zip v0.13.1
git archive --format=tar.gz --prefix=MDStudio/ -o ../MDStudio-0.13.1-Linux.tar.gz v0.13.1
gh release create v0.13.1 ../MDStudio-0.13.1-Windows.zip ../MDStudio-0.13.1-Linux.tar.gz --title "MDStudio 0.13.1" --notes "First public source release. User-level installers for Windows and Linux; Python 3.12 and internet access required."
```

GitHub также автоматически предлагает Source code (zip) и Source code (tar.gz). Архивы Windows/Linux содержат одинаковые исходники, различаются форматом архива. Они не являются автономными бинарными установщиками. Windows: install.bat; Linux: install.sh.

## 3. Следующие версии

```
git add .
git status
git commit -m "Describe changes"
git push
git tag v0.14.0
git push origin v0.14.0
```

Затем создай новый release аналогично предыдущему. Не используй force push для обычного обновления.
