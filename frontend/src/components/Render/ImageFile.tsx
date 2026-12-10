import { useEffect, useState } from "react"
import { type RenderableFile, useFileBlob } from "./fileSource"

const ImageFile = ({ file }: { file: RenderableFile }) => {
  const blob = useFileBlob(file)

  // Create the URL in an effect: StrictMode runs an effect, cleans it up and
  // runs it again on mount, so a memoized URL would be revoked while the
  // <img> still points at it. The second run creates a fresh URL.
  const [imageUrl, setImageUrl] = useState<string | null>(null)
  useEffect(() => {
    const url = URL.createObjectURL(blob)
    setImageUrl(url)
    return () => URL.revokeObjectURL(url)
  }, [blob])

  if (!imageUrl) return null

  return (
    <img
      src={imageUrl}
      alt="Rendered file"
      className="max-h-[500px] object-contain"
    />
  )
}

export default ImageFile
