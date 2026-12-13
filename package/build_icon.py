from PySide6.QtCore import QByteArray,QBuffer,QIODevice,Qt
from PySide6.QtGui import QImage,QPainter
from PySide6.QtSvg import QSvgRenderer
import struct
def build_icon(svg, target):
    renderer = QSvgRenderer(str(svg))
    assert renderer.isValid()
    sizes = (16,20,24,32,40,48,64,96,128,256)
    header = struct.pack('<HHH',0,1,len(sizes))
    body = bytearray()
    for n in sizes:
        img = QImage(4*n,4*n,QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(Qt.GlobalColor.transparent)
        painter = QPainter(img)
        renderer.render(painter)
        painter.end()
        out = QBuffer()
        out.open(QIODevice.OpenModeFlag.WriteOnly)
        assert img.scaled(n,n,Qt.AspectRatioMode.IgnoreAspectRatio,Qt.TransformationMode.SmoothTransformation).save(out,'PNG')
        data = bytes(out.data())
        header += struct.pack('<BBBBHHII',n%256,n%256,0,0,1,32,len(data),6+16*len(sizes)+len(body))
        body.extend(data)
    target.parent.mkdir(parents=True,exist_ok=True)
    target.write_bytes(header+body)
