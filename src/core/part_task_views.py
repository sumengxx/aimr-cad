"""Read-only SolidWorks workbench views, bound to an accepted part hash."""

from contextlib import contextmanager
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

from bridge.sw_session import cast
from . import workflow_runner as workflow


# The flange is sketched on Front and extruded along model Z. The labels here
# describe the part, so the face-on drawing is "top" even in that orientation.
VIEWS = {
    "isometric": (7, "ViewDisplayShaded"),
    "top": (1, "ViewDisplayHiddenremoved"),
    "side": (5, "ViewDisplayHiddengreyed"),
}


class PreviewUnavailable(RuntimeError):
    """A known bitmap/render failure, independent of geometry acceptance."""


@contextmanager
def _without_origins(session, model):
    session.require_active_document(model)
    extension = cast(model.Extension, "IModelDocExtension")
    # swDisplayOrigins, swDetailingNoOptionSpecified from installed swconst.
    original = extension.GetUserPreferenceToggle(6, 0)
    try:
        if original and not extension.SetUserPreferenceToggle(6, 0, False):
            raise PreviewUnavailable("SolidWorks 未能隐藏取景中的原点标记")
        yield
    finally:
        if original:
            session.require_active_document(model)
            if not extension.SetUserPreferenceToggle(6, 0, True):
                raise RuntimeError("PREVIEW_ORIGIN_RESTORE_FAILED")


def _image(bitmap):
    with Image.open(bitmap) as source:
        return source.convert("RGB")


def _line_alpha(picture):
    red, green, blue = picture.split()
    lightest = ImageChops.lighter(ImageChops.lighter(red, green), blue)
    darkest = ImageChops.darker(ImageChops.darker(red, green), blue)
    neutral = ImageChops.subtract(lightest, darkest).point(lambda n: 255 if n < 55 else 0)
    ink = ImageOps.grayscale(picture).point(lambda n: min(255, max(0, (194 - n) * 5)))
    return ImageChops.multiply(ink, neutral)


def _render_png(bitmap, target, *, outline=None):
    picture = _image(bitmap)
    width, height = picture.size
    alpha = _line_alpha(_image(outline) if outline else picture)
    # Ignore native viewport icons near the corners, independent of screen size.
    frame = (round(width * .04), round(height * .04),
             round(width * .96), round(height * .96))
    center = alpha.crop(frame)
    box = center.getbbox()
    if box is None or box[2] - box[0] < width * .15 or box[3] - box[1] < 12:
        raise PreviewUnavailable("SolidWorks 位图中没有可辨识的零件视图")
    if box[0] == 0 or box[1] == 0 or box[2] == center.width or box[3] == center.height:
        raise PreviewUnavailable("SolidWorks 零件视图超出取景范围")
    x0, y0, x1, y1 = box
    crop = (x0 + frame[0] - 10, y0 + frame[1] - 10,
            x1 + frame[0] + 10, y1 + frame[1] + 10)
    alpha = alpha.crop(crop)
    if outline:
        contour = alpha.point(lambda n: 255 if n > 35 else 0).filter(ImageFilter.MaxFilter(3))
        ImageDraw.floodfill(contour, (0, 0), 128)
        alpha = contour.point(lambda n: 0 if n == 128 else 255)
        if alpha.histogram()[255] < alpha.width * alpha.height * .25:
            raise PreviewUnavailable("SolidWorks 等轴测轮廓未闭合")
        result = picture.crop(crop).convert("L").convert("RGB")
    else:
        result = Image.new("RGB", alpha.size, "#173e32")
    result.putalpha(alpha)
    result.save(target)


def capture(session, model_path, run_dir, part_sha256):
    """Capture three orientations from the already open read-only model."""
    model_path = Path(model_path).resolve()
    run_dir = Path(run_dir).resolve()
    model = session.model
    directory = run_dir / "views"
    directory.mkdir(exist_ok=True)
    with _without_origins(session, model):
        entries = _capture_views(session, model, model_path, directory)
    if workflow.sha(model_path) != part_sha256:
        raise RuntimeError("PREVIEW_SOURCE_CHANGED")
    workflow.atomic(directory / "manifest.json", dict(part_sha256=part_sha256, views=entries))


def _capture_views(session, model, model_path, directory):
    entries = {}
    for role, (view_id, mode) in VIEWS.items():
        session.require_active_document(model)
        if Path(model.GetPathName()).resolve() != model_path:
            raise RuntimeError("PREVIEW_DOCUMENT_MISMATCH")
        model.ClearSelection2(True)
        model.ShowNamedView2("", view_id)
        getattr(model, mode)()
        model.ViewZoomtofit2()
        model.ViewZoomout()
        model.ViewZoomout()
        if role == "side":
            model.ViewZoomout()
        model.GraphicsRedraw2()
        bmp = directory / f"{role}.bmp"
        png = bmp.with_suffix(".png")
        outline = directory / "silhouette.bmp" if role == "isometric" else None
        try:
            if not model.SaveBMP(str(bmp), 1000, 820):
                raise PreviewUnavailable(f"SolidWorks 位图导出失败：{role}")
            if outline:
                model.ViewDisplayHiddenremoved()
                model.GraphicsRedraw2()
                if not model.SaveBMP(str(outline), 1000, 820):
                    raise PreviewUnavailable("SolidWorks 等轴测轮廓导出失败")
            try:
                _render_png(bmp, png, outline=outline)
            except PreviewUnavailable as exc:
                raise PreviewUnavailable(f"{role}: {exc}") from exc
        finally:
            bmp.unlink(missing_ok=True)
            if outline:
                outline.unlink(missing_ok=True)
        entries[role] = dict(path=png.name, sha256=workflow.sha(png))
    return entries


def file_for(run_dir, native_path, role):
    """Serve only a generated bitmap that still matches its accepted part."""
    if role not in VIEWS:
        raise FileNotFoundError("此视图不存在")
    directory = Path(run_dir) / "views"
    manifest = workflow.read(directory / "manifest.json")
    if manifest["part_sha256"] != workflow.sha(native_path):
        raise FileNotFoundError("视图与当前零件版本不匹配")
    entry = manifest["views"].get(role)
    if not entry or entry["path"] != f"{role}.png":
        raise FileNotFoundError("此视图尚未生成")
    path = workflow.inside(directory, directory / entry["path"])
    if workflow.sha(path) != entry["sha256"]:
        raise FileNotFoundError("视图文件校验失败")
    return path
