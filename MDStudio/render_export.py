"""Output naming, alpha handling and frame-by-frame video encoding."""
from pathlib import Path
import shutil
import subprocess
import tempfile
from PySide6.QtGui import QImage, QColor, QPainter

def next_output(directory,stem,extension):
    directory=Path(directory)
    index=1
    while True:
        path=directory/f'{stem}_{index:03d}.{extension}'
        if not path.exists():return path
        index+=1

def blank_image(size,background,transparent=False):
    image=QImage(*size,QImage.Format.Format_RGBA8888 if transparent else QImage.Format.Format_RGB32)
    if image.isNull():raise RuntimeError('Could not allocate blank image.')
    image.fill(QColor(0,0,0,0) if transparent else QColor.fromRgbF(*background))
    return image

def with_background(image,background,transparent=False):
    if image.isNull():raise RuntimeError('Renderer returned an empty image.')
    if transparent:return image
    opaque=QImage(image.size(),QImage.Format.Format_RGB32)
    opaque.fill(QColor.fromRgbF(*background))
    painter=QPainter(opaque)
    try:painter.drawImage(0,0,image)
    finally:painter.end()
    return opaque

def publish_new(source,target):
    """Never replace existing content, including a file created after the save dialog."""
    target=Path(target)
    with target.open('xb') as dst:
        try:
            with Path(source).open('rb') as src:shutil.copyfileobj(src,dst,1024*1024)
        except BaseException:
            dst.close();target.unlink(missing_ok=True);raise

def save_png(image,target):
    target=Path(target)
    with tempfile.TemporaryDirectory(prefix='.mdstudio_',dir=target.parent) as directory:
        tmp=Path(directory)/'image.png'
        if not image.save(str(tmp),'PNG'):raise RuntimeError('PNG could not be saved.')
        publish_new(tmp,target)

class ExportCancelled(Exception):pass

def export_animation(target,frames,size,fps,get_image,background,progress=lambda done,total:True):
    """Render one full frame at a time; pass RGBA to FFmpeg over stdin (no image cache)."""
    import imageio_ffmpeg
    target=Path(target);extension=target.suffix.lower();width,height=size
    if extension not in ('.mp4','.gif'):raise ValueError('Select MP4 or GIF.')
    if not frames or fps<=0:raise ValueError('Select a valid frame range and FPS.')
    if extension=='.mp4' and (width%2 or height%2):
        raise ValueError('MP4 requires even width and height. Change the resolution or use GIF.')
    executable=imageio_ffmpeg.get_ffmpeg_exe()
    with tempfile.TemporaryDirectory(prefix='.mdstudio_',dir=target.parent) as directory:
        tmp=Path(directory)/('animation'+extension);log=Path(directory)/'ffmpeg.log'
        cmd=[executable,'-hide_banner','-loglevel','error','-nostdin','-y','-f','rawvideo','-pixel_format','rgba','-video_size',f'{width}x{height}','-framerate',str(fps),'-i','pipe:0','-an']
        if extension=='.mp4':
            cmd+=['-c:v','libx264','-crf','18','-preset','medium','-pix_fmt','yuv420p','-movflags','+faststart']
        else:
            cmd+=['-filter_complex_threads','1','-filter_complex','[0:v]split[a][b];[a]palettegen=stats_mode=single:reserve_transparent=0[p];[b][p]paletteuse=new=1','-loop','0']
        cmd+=[str(tmp)]
        with log.open('wb') as errors:
            process=subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=errors,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            try:
                for done,frame in enumerate(frames):
                    if not progress(done,len(frames)):raise ExportCancelled()
                    image=with_background(get_image(frame),background).convertToFormat(QImage.Format.Format_RGBA8888)
                    if image.width()!=width or image.height()!=height:raise RuntimeError('Unexpected rendered frame dimensions.')
                    process.stdin.write(image.constBits())
                if not progress(len(frames),len(frames)):raise ExportCancelled()
                process.stdin.close()
                if process.wait()!=0:raise RuntimeError('FFmpeg failed: '+log.read_text(errors='replace').strip())
            except BrokenPipeError:
                process.wait()
                raise RuntimeError('FFmpeg failed: '+log.read_text(errors='replace').strip())
            finally:
                if process.poll() is None:
                    process.kill();process.wait()
                if not process.stdin.closed:
                    try:process.stdin.close()
                    except OSError:pass
        if not tmp.is_file() or not tmp.stat().st_size:raise RuntimeError('FFmpeg returned no output.')
        publish_new(tmp,target)
