"""Worker entry point. Each parser owns its PDF engine and document state."""
import json
from pathlib import Path
import sys
import traceback

import server


def merge(output, inputs):
    import fitz
    with fitz.open() as combined:
        for index, source in enumerate(inputs, 1):
            try:
                with fitz.open(source) as pdf:
                    if not pdf.is_pdf or pdf.needs_pass or not pdf.page_count:
                        raise ValueError("空白或密码保护")
                    combined.insert_pdf(pdf)
            except Exception as exc:
                raise ValueError(f"第 {index} 份 PDF 无法合并，请核对文件是否损坏或加密") from exc
        combined.save(output, garbage=3, deflate=True)


def parse(root, stage, source, job_id, name, progress):
    path = Path(progress)
    last = None

    def report(phase, percent, page=None, pages=None, error=None):
        nonlocal last
        key = (phase, percent, error)
        if key == last:
            return
        temp = path.with_suffix(".tmp")
        try:
            temp.write_text(json.dumps(dict(phase=phase, percent=percent, page=page, pages=pages, error=error),
                                       ensure_ascii=False), encoding="utf-8")
            temp.replace(path)
            last = key
        except OSError:
            pass

    try:
        server.parse_project(source, stage, job_id, name, root, report)
    except Exception as exc:
        report("解析失败", 0, error=str(exc))
        raise
    finally:
        path.with_suffix(".tmp").unlink(missing_ok=True)


if __name__ == "__main__":
    command, *args = sys.argv[1:]
    try:
        if command == "merge":
            merge(args[0], args[1:])
        elif command == "parse":
            parse(*args)
        else:
            raise ValueError("未知 PDF 任务")
    except Exception as exc:
        if command == "merge":
            print(str(exc), file=sys.stderr)
        else:
            traceback.print_exc()
        sys.exit(1)
