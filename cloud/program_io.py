"""In-memory file protocol loaded *as source* by the isolated Python worker only.
There are no filesystem or API handles in the program input.
"""
import base64
import contextlib
import io
import json
import struct
import zlib


def process(request):
    outputs=[]
    tables=[]
    documents=[dict(name=f["name"],content=base64.b64decode(f["body"])) for f in request["documents"]]

    def emit_file(name,content):
        if isinstance(content,str):content=content.encode("utf-8")
        if not isinstance(content,(bytes,bytearray)) or not content:raise ValueError("content")
        outputs.append(dict(name=name,body=base64.b64encode(content).decode("ascii")))

    def emit_png(name,width,height,pixels):
        if not 0<width<=4096 or not 0<height<=4096:raise ValueError("dimensions")
        raw=bytes(pixels)
        step=len(raw)//(width*height)
        if step not in (3,4) or len(raw)!=width*height*step:raise ValueError("pixels")
        def chunk(kind,body):
            return struct.pack(">I",len(body))+kind+body+struct.pack(">I",zlib.crc32(kind+body))
        stride=width*step
        stream=b"".join(b"\0"+raw[i:i+stride] for i in range(0,len(raw),stride))
        header=struct.pack(">IIBBBBB",width,height,8,2 if step==3 else 6,0,0,0)
        emit_file(name,b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",header)+chunk(b"IDAT",zlib.compress(stream))+chunk(b"IEND",b""))

    def emit_workbook(name,sheets):
        outputs.append(dict(name=name,sheets=sheets))

    def emit_table(title,columns,rows,formats=None):
        table=dict(title=title,columns=columns,rows=rows)
        if formats is not None:table["formats"]=formats
        tables.append(table)

    env=dict(__name__="__main__",data=request["input"],documents=documents,emit_file=emit_file,emit_table=emit_table,
             emit_png=emit_png,emit_workbook=emit_workbook)
    printed=io.StringIO()
    with contextlib.redirect_stdout(printed):
        exec(compile(request["source"],"analysis.py","exec"),env)
    print(json.dumps(dict(text=printed.getvalue(),outputs=outputs,tables=tables),ensure_ascii=False,allow_nan=False))


if __name__=="__main__":
    process(data)
