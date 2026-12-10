import { useEffect, useMemo } from "react";
import { type RenderableFile, useFileBlob, useFileText } from "./fileSource";

const RASTER_TYPES: Record<string, string> = {
  png: "image/png",
  jpeg: "image/jpeg",
};

const imageClassName = "max-h-[500px] object-contain";

/**
 * Run outputs are untrusted. SVG can carry script, which a same-origin `blob:`
 * URL would execute in the portal's origin once opened directly (e.g. "Open
 * image in new tab"). A `data:` URL document always gets an opaque origin, so
 * the SVG can never reach the portal's storage, while `<img>` keeps the same
 * sizing and zoom behaviour (and never runs SVG script inline).
 */
const SvgImage = ({ file }: { file: RenderableFile }) => {
  const svg = useFileText(file);
  const imageUrl = useMemo(
    () => `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`,
    [svg],
  );
  return <img src={imageUrl} alt="Rendered file" className={imageClassName} />;
};

const RasterImage = ({ file }: { file: RenderableFile }) => {
  const blob = useFileBlob(file);

  // Pin the blob's type to the raster type the renderer was chosen for, so a
  // response labelled `image/svg+xml` cannot turn this into a same-origin SVG
  // document. `<img>` sniffs raster formats, so the label never breaks display.
  // One URL per blob, released when the image is swapped out or unmounted.
  const imageUrl = useMemo(
    () =>
      URL.createObjectURL(
        blob.slice(
          0,
          blob.size,
          RASTER_TYPES[file.file_type ?? ""] ?? "application/octet-stream",
        ),
      ),
    [blob, file.file_type],
  );
  useEffect(() => {
    const url = URL.createObjectURL(blob);
    setImageUrl(url);
    return () => URL.revokeObjectURL(url);
  }, [blob]);

  if (!imageUrl) return null;

  return <img src={imageUrl} alt="Rendered file" className={imageClassName} />;
};

const ImageFile = ({ file }: { file: RenderableFile }) =>
  file.file_type === "svg" ? (
    <SvgImage file={file} />
  ) : (
    <RasterImage file={file} />
  );

export default ImageFile;
