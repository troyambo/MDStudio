import sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from PySide6.QtGui import QImage,QColor
from render_export import next_output,with_background,save_png,export_animation,ExportCancelled

class TestRenderExport(unittest.TestCase):
    def test_alpha_and_background(self):
        im=QImage(2,2,QImage.Format.Format_RGBA8888);im.fill(QColor(0,0,0,0))
        im.setPixelColor(0,0,QColor(255,0,0,128))
        self.assertTrue(with_background(im,(1,1,1),True).hasAlphaChannel())
        white=with_background(im,(1,1,1));self.assertFalse(white.hasAlphaChannel())
        self.assertEqual(white.pixelColor(1,1).getRgb(),(255,255,255,255))
        self.assertEqual(white.pixelColor(0,0).getRgb(),(255,127,127,255))
        blue=with_background(im,(0,0,1))
        self.assertEqual(blue.pixelColor(1,1).getRgb(),(0,0,255,255))
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'white.png';save_png(white,path)
            decoded=QImage(str(path));self.assertFalse(decoded.hasAlphaChannel())
            self.assertEqual(decoded.pixelColor(1,1).getRgb(),(255,255,255,255))

    def test_numbering_and_never_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            d=Path(d);p=next_output(d,'render','png');self.assertEqual(p.name,'render_001.png')
            im=QImage(4,4,QImage.Format.Format_RGB32);im.fill(QColor('white'))
            save_png(im,p);data=p.read_bytes()
            self.assertEqual(next_output(d,'render','png').name,'render_002.png')
            with self.assertRaises(FileExistsError):save_png(im,p)
            self.assertEqual(p.read_bytes(),data)
            self.assertEqual(list(d.iterdir()),[p])

    def test_gif_mp4_and_cancellation(self):
        import imageio_ffmpeg
        def get_image(i):
            im=QImage(64,64,QImage.Format.Format_RGBA8888);im.fill(QColor(50+i*50,40,200,255));return im
        with tempfile.TemporaryDirectory() as d:
            d=Path(d)
            for ext in ('gif','mp4'):
                with self.subTest(extension=ext):
                    p=d/f'test.{ext}';seen=[]
                    export_animation(p,range(3),(64,64),10,get_image,(1,1,1),lambda n,t:seen.append(n) or True)
                    self.assertEqual(seen,[0,1,2,3]);self.assertGreater(p.stat().st_size,100)
                    import subprocess
                    decoded=subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),'-v','error','-i',str(p),'-f','rawvideo','-pix_fmt','rgb24','pipe:1'],capture_output=True,check=True).stdout
                    self.assertEqual(len(decoded),3*64*64*3)
            p=d/'cancel.mp4'
            with self.assertRaises(ExportCancelled):export_animation(p,range(3),(64,64),10,get_image,(1,1,1),lambda n,t:n==0)
            self.assertFalse(p.exists());self.assertEqual(sorted(x.name for x in d.iterdir()),['test.gif','test.mp4'])
