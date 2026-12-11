"""扫描页 OCR 多后端适配（RapidOCR → Tesseract 中文 → Windows 原生 OCR）。

在缺少 OCR 引擎的环境不会崩溃，而是明确返回可用状态供前端提示未覆盖扫描页。
"""
import os
import shutil
import subprocess
import sys
import tempfile
import json

HERE = os.path.dirname(os.path.abspath(__file__))
OCR_DIR = os.path.join(HERE, "_ocr")
_ENGINE = None
_BACKEND = None


def _has_tesseract_chi() -> bool:
    if not shutil.which("tesseract"):
        return False
    try:
        out = subprocess.check_output(["tesseract", "--list-langs"], stderr=subprocess.STDOUT, text=True, timeout=5)
        return "chi_sim" in out
    except Exception:
        return False


def backend_status() -> dict:
    """探测当前运行环境可用的 OCR 后端。"""
    global _BACKEND
    if _BACKEND is not None:
        return dict(_BACKEND)
    if OCR_DIR not in sys.path:
        sys.path.insert(0, OCR_DIR)
    try:
        import rapidocr_onnxruntime  # noqa: F401
        _BACKEND = {"available": True, "engine": "rapidocr_onnxruntime", "note": "已就绪（离线 RapidOCR）"}
        return dict(_BACKEND)
    except Exception:
        pass
    if _has_tesseract_chi():
        _BACKEND = {"available": True, "engine": "tesseract", "note": "已就绪（Tesseract chi_sim）"}
        return dict(_BACKEND)
    if os.name == "nt":
        _BACKEND = {"available": True, "engine": "windows_ocr", "note": "Windows 原生 OCR（按页触发）"}
        return dict(_BACKEND)
    _BACKEND = {
        "available": False,
        "engine": "none",
        "note": "当前环境未安装 RapidOCR 或 Tesseract 中文语言包；扫描页暂无法自动转文本，需安装 rapidocr-onnxruntime 或人工核原页",
    }
    return dict(_BACKEND)


def _engine():
    global _ENGINE
    if _ENGINE is None:
        if OCR_DIR not in sys.path:
            sys.path.insert(0, OCR_DIR)
        from rapidocr_onnxruntime import RapidOCR  # noqa: WPS433
        _ENGINE = RapidOCR()
    return _ENGINE


def _tesseract_png(png_bytes: bytes) -> str:
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
        tf.write(png_bytes)
        path = tf.name
    try:
        return subprocess.check_output(
            ["tesseract", path, "stdout", "-l", "chi_sim+eng", "--psm", "6"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=20,
        ).strip()
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def page_text(pdf_path: str, p: int, width: int = 1200) -> str:
    """渲染第 p 页（1 起）并识别，返回按行拼接的文本。"""
    st = backend_status()
    if not st["available"]:
        return ""
    if os.name == "nt" and os.environ.get("PDFBLOCKS_USE_VENDOR", "1") != "0":
        sys.path.insert(0, os.path.join(os.path.dirname(HERE), "..", "_vendor"))
    import fitz

    doc = fitz.open(pdf_path)
    try:
        page = doc[p - 1]
        zoom = width / max(1.0, float(page.rect.width))
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
        png = pix.tobytes("png")
        if st["engine"] == "rapidocr_onnxruntime":
            res, _ = _engine()(png)
            return "\n".join(x[1] for x in (res or []))
        if st["engine"] == "tesseract":
            return _tesseract_png(png)
        if st["engine"] == "windows_ocr":
            return windows_png(png).get('text','')
        return ""
    finally:
        doc.close()


def windows_png(png):
    script=os.path.join(HERE,'windows_ocr.ps1')
    if not os.path.isfile(script):raise RuntimeError('缺少Windows OCR脚本：windows_ocr.ps1')
    with tempfile.TemporaryDirectory(prefix='pdf-ocr-') as folder:
        path=os.path.join(folder,'page.png')
        with open(path,'wb') as fh:fh.write(png)
        # 以普通命令执行本项目的WinRT代码，不修改或绕过系统执行策略。
        with open(script,encoding='utf-8-sig') as fh:code=fh.read()
        env=os.environ.copy();env['PDFBLOCKS_OCR_IMAGE']=path
        proc=subprocess.run([os.path.join(os.environ.get('SystemRoot','C:/Windows'),'System32/WindowsPowerShell/v1.0/powershell.exe'),'-NoProfile','-Command','& {\n'+code+'\n} -ImagePath $env:PDFBLOCKS_OCR_IMAGE'],env=env,capture_output=True,timeout=120,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        if proc.returncode:raise RuntimeError(proc.stderr.decode('utf-8',errors='replace')[-500:])
        return json.loads(proc.stdout.decode('utf-8-sig'))


def region_text(page, box, width=1800, remove_red=False, red_letters=False):
    """Targeted document footer OCR; red-channel pass reduces seal overlap on dates."""
    import fitz,io
    pix=page.get_pixmap(matrix=fitz.Matrix(width/max(1,box.width),width/max(1,box.width)),clip=box,colorspace=fitz.csRGB,alpha=False)
    png=pix.tobytes('png')
    if red_letters:
        from PIL import Image,ImageChops
        im=Image.open(io.BytesIO(png)).convert('RGB');r,g,b=im.split()
        mask=ImageChops.multiply(ImageChops.subtract(r,g).point(lambda v:255 if v>30 else 0),
                                 ImageChops.subtract(r,b).point(lambda v:255 if v>25 else 0))
        bounds=mask.getbbox()
        if not bounds:return ''
        im=ImageChops.invert(mask.crop(bounds))
        # Red-letter document heads commonly use tall condensed glyphs.
        im=im.resize((im.width,max(1,round(im.height*.65))))
        out=io.BytesIO();im.save(out,format='PNG');png=out.getvalue()
    elif remove_red:
        from PIL import Image
        im=Image.open(io.BytesIO(png)).getchannel('R');out=io.BytesIO();im.save(out,format='PNG');png=out.getvalue()
    engine=backend_status()['engine']
    if engine=='windows_ocr':return windows_png(png).get('text','')
    if engine=='tesseract':return _tesseract_png(png)
    if engine=='rapidocr_onnxruntime':return '\n'.join(x[1] for x in (_engine()(png)[0] or []))
    return ''
