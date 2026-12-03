"""Сервер без окна (например, для VPS). Запуск:  python server.py --port 40000 --password МОЙПАРОЛЬ
Это то же самое, что  python voicechat.py --server ...  Библиотеки устанавливать не нужно.
Если сервер нужен на своём компьютере, проще включить режим администратора в программе."""
import os
import runpy
import sys

here = os.path.dirname(os.path.abspath(__file__))
sys.argv.insert(1, "--server")
runpy.run_path(os.path.join(here, "voicechat.py"), run_name="__main__")
