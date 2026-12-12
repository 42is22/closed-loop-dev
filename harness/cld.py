# -*- coding: utf-8 -*-
"""closed-loop-dev 하네스 진입점 — 표준 라이브러리만 쓴다(Python 3.11+).

사용 예:
    python .cld/harness/cld.py status
    python .cld/harness/cld.py prompt build P2 --out prompt.txt
    python .cld/harness/cld.py handover check
    python .cld/harness/cld.py gates plan --changed HEAD
    python .cld/harness/cld.py gates run --changed HEAD --out <스크래치>
    python .cld/harness/cld.py patch spec.json --check
    python .cld/harness/cld.py tree <rev> --out <스크래치>/tree
    python .cld/harness/cld.py verify scope <base> <head>

하위 명령의 자세한 인자는 ``python cld.py <명령> --help`` 로 본다.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
# 긴 경로가 꺼진 Windows 에서 이 폴더가 241자를 넘으면 cldlib 모듈 경로(폴더 + 19자)가 260자에 닿아 import 가 실패한다
# (저장소 루트 228 ~ 239자 · exit 1 — 훅이면 막지 않는 오류라 가드가 열린다 · T-19 사실 10). \\?\ 접두를 붙인 경로는 그 설정과
# 상관없이 열린다(config._fs 와 같다). 문턱 200자는 여유를 둔 값이다. 장치 경로(\\.\C:\…)는 덮지 않는다
if os.name == "nt" and len(HERE) > 200 and not HERE.startswith("\\\\?\\"):
    HERE = "\\\\?\\UNC\\" + HERE[2:] if HERE.startswith("\\\\") else "\\\\?\\" + HERE
sys.path.insert(0, HERE)
# 대상 저장소의 사본(.cld/harness)에 __pycache__ 를 남기지 않는다 — 추적 안 된 pyc 가 작업 트리를 더럽혀 gates run 증거가 dirty 가
# 되고 verify record · ship check 3 · 5 가 늘 ✗ 다(T-49). 이 프로세스에만 걸린다(게이트 자식 프로세스는 그대로)
sys.dont_write_bytecode = True

from cldlib.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
