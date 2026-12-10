import { useMutation, useQueryClient } from "@tanstack/react-query"
import { useState } from "react"
import type { FilePublic } from "../../client"
import { renameFileMutation } from "../../client/@tanstack/react-query.gen"
import useCustomToast from "../../hooks/useCustomToast"
import { handleError } from "../../utils"

interface EditableFileNameProps {
  file: FilePublic
  editable?: boolean
}

const EditableFileName = ({ file, editable = true }: EditableFileNameProps) => {
  const queryClient = useQueryClient()
  const showToast = useCustomToast()
  const [displayName, setDisplayName] = useState(file.name)
  const [editing, setEditing] = useState(false)
  const renameFile = useMutation({
    ...renameFileMutation(),
    onSuccess: (renamed) => {
      showToast("Success", "File renamed successfully.", "success")
      // The API sanitises the name, so show what it stored instead of what was
      // typed, and refetch the file itself: its query key is not under
      // "files", so invalidating that alone leaves the page stale.
      setDisplayName(renamed.name)
      queryClient.invalidateQueries({ queryKey: ["files"] })
      queryClient.invalidateQueries({ queryKey: [{ _id: "filesReadFile" }] })
    },
    onError: (error) => {
      handleError(error, showToast)
      setDisplayName(file.name)
    },
  })

  const submit = () => {
    setEditing(false)
    const name = displayName.trim()
    if (name && name !== file.name) {
      renameFile.mutate({ path: { id: file.id }, query: { name } })
    } else setDisplayName(file.name)
  }

  if (editing && editable) {
    return (
      <input
        value={displayName}
        onChange={(event) => setDisplayName(event.target.value)}
        onBlur={submit}
        onKeyDown={(event) => {
          if (event.key === "Enter") submit()
          if (event.key === "Escape") {
            setDisplayName(file.name)
            setEditing(false)
          }
        }}
        className="w-full bg-transparent text-2xl outline-none md:text-3xl lg:text-4xl"
      />
    )
  }

  return (
    <button
      type="button"
      disabled={!editable}
      className="w-auto text-left text-2xl disabled:cursor-default md:text-3xl lg:text-4xl"
      onClick={() => setEditing(true)}
    >
      {displayName}
    </button>
  )
}

export default EditableFileName
