"""独立版入口。--check 在离线打包测试中检查资源和运行库，不打开窗口。"""
import sys

from cardmaker.gui.app import ICON, main

if sys.argv[1:] == ["--check"]:
    import genanki
    import numpy as np
    import pymupdf
    from openai import OpenAI
    from cardmaker.ingest.ocr.qota import QotaOCR
    from cardmaker.ingest.ocr.rapid_fusion import RapidFusionOCR
    from cardmaker.templates.loader import load_template

    assert ICON.exists() and load_template("vocab_book").note_type == "vocab"
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((30, 30), "test")
        assert "test" in pdf[0].get_text()
    with OpenAI(api_key="offline") as client:
        assert client.chat.completions
    for engine in (RapidFusionOCR(), QotaOCR()):
        assert not engine.recognize(np.full((80, 320, 3), 255, dtype=np.uint8))
    print("CardMaker OK")
else:
    raise SystemExit(main())
