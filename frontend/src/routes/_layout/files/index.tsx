import {
  keepPreviousData,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { createFileRoute, useNavigate } from "@tanstack/react-router";
import {
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  Download,
  FolderOpen,
  LoaderCircle,
  MoreVertical,
  Pencil,
  Search,
  Trash2,
} from "lucide-react";
import {
  type KeyboardEvent,
  type MouseEvent,
  useEffect,
  useState,
} from "react";
import { BsFolder } from "react-icons/bs";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { humanReadableFileSize } from "@/lib/format";
import { cn } from "@/lib/utils";
import type { FilePublic, FileTypeEnum } from "../../../client";
import { FilesService } from "../../../client";
import {
  BulkDeleteMenu,
  type BulkDeleteMode,
} from "../../../components/Common/BulkDeleteMenu";
import { ConfirmationDialog } from "../../../components/Common/ConfirmationDialog";
import { PaginatedTableFooter } from "../../../components/Common/PaginatedTableFooter";
import ViewModeButtons from "../../../components/Common/ViewModeButtons";
import CreateGroupButton from "../../../components/Files/CreateGroupButton";
import FileSourceRunLink from "../../../components/Files/FileSourceRunLink";
import StorageStats from "../../../components/Files/StorageStats";
import FileUpload from "../../../components/Files/UploadFileButtonWithProgress";
import useCustomToast from "../../../hooks/useCustomToast";
import { useDownloadAllFiles } from "../../../hooks/useDownloadAllFiles";
import useViewMode, { type ViewMode } from "../../../hooks/useViewMode";
import { useVisibleIds } from "../../../hooks/useVisibleIds";
import { humanReadableDate } from "../../../utils";

export const Route = createFileRoute("/_layout/files/")({
  component: Files,
  head: () => ({ meta: [{ title: "My Files | CPG Portal" }] }),
});

interface FilesTableProps {
  view: ViewMode;
  selected: string[];
  setSelected: React.Dispatch<React.SetStateAction<string[]>>;
  selectedType: string | null;
  setSelectedType: React.Dispatch<React.SetStateAction<string | null>>;
  typeFilter?: string;
  nameFilter: string;
  orderBy: string;
  setOrderBy: React.Dispatch<React.SetStateAction<string>>;
  setVisibleFileIds: React.Dispatch<React.SetStateAction<string[]>>;
}

type SortColumn = "name" | "file_type" | "size" | "created_at" | "updated_at";

const sortLabels: Record<SortColumn, string> = {
  name: "Name",
  file_type: "Type",
  size: "Size",
  created_at: "Created",
  updated_at: "Updated",
};

interface FileActionsMenuProps {
  file: FilePublic;
}

const getDownloadUrl = async (fileId: string) => {
  const token = (await FilesService.getDownloadToken({ path: { id: fileId } }))
    .data;
  return `${import.meta.env.VITE_API_URL}/api/v1/files/download/${token}`;
};

function FileActionsMenu({ file }: FileActionsMenuProps) {
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [renameOpen, setRenameOpen] = useState(false);
  const [renameValue, setRenameValue] = useState(file.name);
  const queryClient = useQueryClient();
  const showToast = useCustomToast();
  const isGroup = file.is_group && file.children && file.children.length > 0;
  const { downloadAll } = useDownloadAllFiles();

  const ungroupMutation = useMutation({
    mutationFn: () => FilesService.ungroupFile({ path: { id: file.id } }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["files"] });
      queryClient.invalidateQueries({ queryKey: ["files-count"] });
      queryClient.invalidateQueries({ queryKey: [{ _id: "getFilesStats" }] });
    },
    onError: () => {
      showToast("Error", "Failed to ungroup file.", "error");
    },
  });

  const deleteMutation = useMutation({
    mutationFn: () =>
      FilesService.deleteFile({ path: { id: file.id }, throwOnError: true }),
    onSuccess: () => {
      showToast("Success", "File removed from My Files.", "success");
      setDeleteOpen(false);
    },
    onError: () => {
      showToast("An error occurred.", "Failed to delete file.", "error");
    },
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: ["files"] });
      queryClient.invalidateQueries({ queryKey: ["files-count"] });
      queryClient.invalidateQueries({ queryKey: [{ _id: "getFilesStats" }] });
      queryClient.invalidateQueries({ queryKey: [{ _id: "runsReadRun" }] });
    },
  });

  const renameMutation = useMutation({
    mutationFn: (name: string) =>
      FilesService.renameFile({ path: { id: file.id }, query: { name } }),
    onSuccess: () => {
      showToast("Success", "File renamed successfully.", "success");
      setRenameOpen(false);
      queryClient.invalidateQueries({ queryKey: ["files"] });
    },
    onError: (error: any) => {
      showToast(
        "Error",
        error?.response?.data?.detail ||
          "An error occurred while renaming the file.",
        "error",
      );
    },
  });

  const downloadFiles = async () => {
    if (isGroup) {
      await downloadAll([file], file.name);
      return;
    }
    const url = await getDownloadUrl(file.id);
    window.open(url, "_blank");
  };
  const showRename = () => {
    setRenameValue(file.name);
    setRenameOpen(true);
  };
  const rename = () => {
    const name = renameValue.trim();
    if (name && name !== file.name) {
      renameMutation.mutate(name);
    } else {
      setRenameOpen(false);
    }
  };

  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button variant="outline" size="icon" aria-label="File actions">
            <MoreVertical className="size-4" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end">
          <DropdownMenuItem
            onClick={(event) => event.stopPropagation()}
            onSelect={() => void downloadFiles()}
          >
            <Download className="size-4" />
            Download
          </DropdownMenuItem>
          <DropdownMenuItem
            onClick={(event) => event.stopPropagation()}
            onSelect={showRename}
          >
            <Pencil className="size-4" />
            Rename
          </DropdownMenuItem>
          {isGroup && (
            <DropdownMenuItem
              disabled={ungroupMutation.isPending}
              onClick={(event) => event.stopPropagation()}
              onSelect={() => ungroupMutation.mutate()}
            >
              {ungroupMutation.isPending ? (
                <LoaderCircle className="size-4 animate-spin" />
              ) : (
                <FolderOpen className="size-4" />
              )}
              Ungroup
            </DropdownMenuItem>
          )}
          <DropdownMenuItem
            variant="destructive"
            onClick={(event) => event.stopPropagation()}
            onSelect={() => setDeleteOpen(true)}
          >
            <Trash2 className="size-4" />
            Delete
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      <ConfirmationDialog
        open={deleteOpen}
        onOpenChange={setDeleteOpen}
        title="Delete File"
        description={`Remove ${file.name} from My Files? Run outputs will remain in their runs. Other files will be permanently deleted.`}
        confirmLabel="Delete"
        pending={deleteMutation.isPending}
        onConfirm={() => deleteMutation.mutate()}
      />
      <Dialog open={renameOpen} onOpenChange={setRenameOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Rename File</DialogTitle>
          </DialogHeader>
          <Input
            value={renameValue}
            onChange={(event) => setRenameValue(event.target.value)}
            onKeyDown={(event) => event.key === "Enter" && rename()}
            autoFocus
          />
          <DialogFooter>
            <Button variant="ghost" onClick={() => setRenameOpen(false)}>
              Cancel
            </Button>
            <Button
              onClick={rename}
              disabled={!renameValue.trim() || renameMutation.isPending}
            >
              {renameMutation.isPending && (
                <LoaderCircle className="animate-spin" />
              )}
              Rename
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}

interface FilesActionsMenuProps {
  selectedIds: string[];
  allCount: number;
  visibleFileIds: string[];
  typeFilter: string;
  nameFilter: string;
  onDeleted: () => void;
}

function FilesActionsMenu({
  selectedIds,
  allCount,
  visibleFileIds,
  typeFilter,
  nameFilter,
  onDeleted,
}: FilesActionsMenuProps) {
  const [deleteMode, setDeleteMode] = useState<BulkDeleteMode | null>(null);
  const queryClient = useQueryClient();
  const showToast = useCustomToast();

  const mutation = useMutation({
    mutationFn: async (mode: BulkDeleteMode) => {
      if (mode === "selected") {
        await Promise.all(
          selectedIds.map((id) =>
            FilesService.deleteFile({ path: { id }, throwOnError: true }),
          ),
        );
        return;
      }
      // "All" means everything the current filters match, not every file the
      // user owns.
      await FilesService.deleteFiles({
        throwOnError: true,
        query:
          mode === "current"
            ? {
                ids: visibleFileIds,
              }
            : {
                top_level_only: true,
                ...(typeFilter !== "all"
                  ? { types: [typeFilter as FileTypeEnum] }
                  : {}),
                ...(nameFilter.trim() ? { name: nameFilter.trim() } : {}),
              },
      });
    },
    onSuccess: () => {
      showToast("Success", "Files removed from My Files.", "success");
      onDeleted();
      setDeleteMode(null);
    },
    onError: () => {
      showToast("An error occurred.", "Failed to delete files.", "error");
    },
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: ["files"] });
      queryClient.invalidateQueries({ queryKey: ["files-count"] });
      queryClient.invalidateQueries({ queryKey: [{ _id: "getFilesStats" }] });
      queryClient.invalidateQueries({ queryKey: [{ _id: "runsReadRun" }] });
    },
  });

  return (
    <BulkDeleteMenu
      allCount={allCount}
      confirmLabel={
        deleteMode === "selected"
          ? "Delete Selected"
          : deleteMode === "current"
            ? "Delete Visible"
            : "Delete All"
      }
      currentCount={visibleFileIds.length}
      descriptionNoun="file"
      mode={deleteMode}
      onConfirm={() => {
        if (deleteMode) mutation.mutate(deleteMode);
      }}
      onModeChange={setDeleteMode}
      pending={mutation.isPending}
      selectedCount={selectedIds.length}
      titleNoun="Files"
      triggerAriaLabel="File actions"
    />
  );
}

function FilesTable({
  view,
  selected,
  setSelected,
  selectedType,
  setSelectedType,
  typeFilter,
  nameFilter,
  orderBy,
  setOrderBy,
  setVisibleFileIds,
}: FilesTableProps) {
  const [pageSize, setPageSize] = useState(20);
  const [page, setPage] = useState(1);
  const [selectionAnchorId, setSelectionAnchorId] = useState<string | null>(
    null,
  );
  const navigate = useNavigate({ from: Route.fullPath });
  const trimmedNameFilter = nameFilter.trim();
  useEffect(() => {
    setPage(1);
  }, []);
  const { data, isLoading, isFetching, isError, error } = useQuery({
    queryKey: ["files", pageSize, page, typeFilter, trimmedNameFilter, orderBy],
    placeholderData: keepPreviousData,
    queryFn: async () =>
      (
        await FilesService.readFiles({
          query: {
            skip: (page - 1) * pageSize,
            limit: pageSize,
            ...(typeFilter && typeFilter !== "all"
              ? { types: [typeFilter as FileTypeEnum] }
              : {}),
            ...(trimmedNameFilter ? { name: trimmedNameFilter } : {}),
            order_by: orderBy,
          },
        })
      ).data,
  });
  const files = data?.data ?? [];
  const totalCount = data?.count ?? 0;
  const pageCount = Math.max(1, Math.ceil(totalCount / pageSize));
  const canSelect = (file: (typeof files)[number]) =>
    file.is_group
      ? selected.length > 0 && file.file_type === selectedType
      : !selected.length || file.file_type === selectedType;
  useVisibleIds(files, setVisibleFileIds);
  useEffect(() => {
    if (!selected.length) {
      setSelectionAnchorId(null);
      setSelectedType(null);
    }
  }, [selected.length, setSelectedType]);
  const toggle = (file: (typeof files)[number]) => {
    setSelectionAnchorId(file.id);
    setSelected((current) =>
      current.includes(file.id)
        ? current.filter((value) => value !== file.id)
        : [...current, file.id],
    );
    setSelectedType(file.file_type ?? null);
  };
  const selectRange = (file: (typeof files)[number]) => {
    if (!selectionAnchorId) {
      toggle(file);
      return;
    }
    const anchorIndex = files.findIndex(
      (item) => item.id === selectionAnchorId,
    );
    const fileIndex = files.findIndex((item) => item.id === file.id);
    if (anchorIndex === -1 || fileIndex === -1) {
      toggle(file);
      return;
    }
    const [start, end] =
      anchorIndex < fileIndex
        ? [anchorIndex, fileIndex]
        : [fileIndex, anchorIndex];
    const rangeIds = files
      .slice(start, end + 1)
      .filter((item) =>
        item.is_group
          ? selected.length > 0 && item.file_type === file.file_type
          : item.file_type === file.file_type,
      )
      .map((item) => item.id);
    setSelectedType(file.file_type ?? null);
    setSelected((current) => Array.from(new Set([...current, ...rangeIds])));
  };
  const handleSelectionClick = (
    file: (typeof files)[number],
    event: MouseEvent | KeyboardEvent,
  ) => {
    if (!canSelect(file)) return;
    if (event.shiftKey) {
      selectRange(file);
      return;
    }
    toggle(file);
  };
  const sortFiles = (column: SortColumn) => {
    setSelected([]);
    setOrderBy((current) => (current === column ? `-${column}` : column));
  };
  const changePage = (nextPage: number) => {
    setPage(Math.min(Math.max(nextPage, 1), pageCount));
  };
  const changePageSize = (nextPageSize: number) => {
    setPageSize(nextPageSize);
  };
  const renderSortableHeading = (column: SortColumn) => {
    const isAscending = orderBy === column;
    const isDescending = orderBy === `-${column}`;
    const Icon = isAscending ? ArrowUp : isDescending ? ArrowDown : ArrowUpDown;

    return (
      <Button
        variant="ghost"
        className="-ml-3 h-8 px-3"
        onClick={() => sortFiles(column)}
        aria-label={`Sort files by ${sortLabels[column]}`}
      >
        {sortLabels[column]}
        <Icon className="ml-2 h-4 w-4" />
      </Button>
    );
  };

  const fileTypeLabel = (file: (typeof files)[number]) =>
    file.is_group
      ? `${file.file_type} (group of ${file.children?.length ?? 0})`
      : file.file_type === "pair"
        ? "paired-end reads"
        : file.file_type;

  const isInteractiveTarget = (target: EventTarget) =>
    (target as Element).closest(
      "button, a, input, [data-selection-cell], [data-file-actions-cell]",
    ) != null;

  // A card and a row behave like a table row: a modified click selects the
  // file, a plain click (or Enter/Space) opens it.
  const activate = (
    file: (typeof files)[number],
    event: MouseEvent | KeyboardEvent,
  ) => {
    if (event.metaKey || event.ctrlKey || event.shiftKey) {
      handleSelectionClick(file, event);
      return;
    }
    navigate({
      to: "/files/$fileId",
      params: { fileId: file.id },
      search: { groupId: undefined },
      resetScroll: true,
    });
  };

  const itemProps = (file: (typeof files)[number]) => ({
    role: "button" as const,
    tabIndex: 0,
    onClick: (event: MouseEvent) => {
      if (isInteractiveTarget(event.target)) return;
      activate(file, event);
    },
    onMouseDown: (event: MouseEvent) => {
      if (isInteractiveTarget(event.target)) return;
      if (event.metaKey || event.ctrlKey || event.shiftKey) {
        event.preventDefault();
      }
    },
    onKeyDown: (event: KeyboardEvent) => {
      if (event.key !== "Enter" && event.key !== " ") return;
      if (isInteractiveTarget(event.target)) return;
      event.preventDefault();
      activate(file, event);
    },
  });

  const renderSelectionControl = (file: (typeof files)[number]) => (
    <div className="shrink-0" data-selection-cell>
      {canSelect(file) ? (
        <Checkbox
          aria-label={`Select file ${file.name}`}
          checked={selected.includes(file.id)}
          onClick={(event) => {
            if (!event.shiftKey) return;
            event.preventDefault();
            handleSelectionClick(file, event);
          }}
          onCheckedChange={() => toggle(file)}
        />
      ) : (
        file.is_group && <BsFolder />
      )}
    </div>
  );

  const renderTags = (file: (typeof files)[number]) =>
    file.tags?.map((tag) => (
      <Badge key={tag} className="bg-cyan-100 text-cyan-800 hover:bg-cyan-100">
        {tag}
      </Badge>
    ));

  const renderFileActions = (file: (typeof files)[number]) => (
    <div className="relative z-10 shrink-0" data-file-actions-cell>
      <FileActionsMenu file={file} />
    </div>
  );

  const renderCard = (file: (typeof files)[number]) => (
    <Card
      key={file.id}
      {...itemProps(file)}
      className={cn(
        "cursor-pointer gap-3 py-4 transition-colors hover:bg-accent/50",
        file.is_group && "border-dashed",
      )}
    >
      <div className="flex min-w-0 items-center gap-2 px-4">
        {renderSelectionControl(file)}
        <span className="min-w-0 flex-1 truncate font-semibold">
          {file.name}
        </span>
        {renderFileActions(file)}
      </div>
      {!!file.tags?.length && (
        <div className="flex flex-wrap items-center gap-1 px-4">
          {renderTags(file)}
        </div>
      )}
      {/* The details sit at the bottom of the card, so cards in a row line
          them up. */}
      <dl className="mt-auto grid grid-cols-2 gap-x-4 gap-y-2 px-4 text-sm">
        <div className="min-w-0">
          <dt className="text-muted-foreground">Type</dt>
          <dd className="truncate">{fileTypeLabel(file)}</dd>
        </div>
        <div className="min-w-0">
          <dt className="text-muted-foreground">Size</dt>
          <dd className="truncate">
            {file.size ? humanReadableFileSize(file.size) : ""}
          </dd>
        </div>
        <div className="min-w-0">
          <dt className="text-muted-foreground">Created</dt>
          <dd className="truncate">{humanReadableDate(file.created_at)}</dd>
        </div>
        <div className="min-w-0">
          <dt className="text-muted-foreground">Updated</dt>
          <dd className="truncate">{humanReadableDate(file.updated_at)}</dd>
        </div>
        {file.source_run && (
          <div className="col-span-2 min-w-0">
            <dt className="text-muted-foreground">Run</dt>
            <dd className="truncate">
              <FileSourceRunLink file={file} />
            </dd>
          </div>
        )}
      </dl>
    </Card>
  );

  const renderListRow = (file: (typeof files)[number]) => (
    <div
      key={file.id}
      {...itemProps(file)}
      className={cn(
        "flex cursor-pointer items-center gap-3 rounded-md border bg-card",
        "px-3 py-2 transition-colors hover:bg-accent/50",
        file.is_group && "border-dashed",
      )}
    >
      {renderSelectionControl(file)}
      <div className="min-w-0 flex-1">
        <div className="truncate font-semibold">{file.name}</div>
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-muted-foreground">
          <span>{fileTypeLabel(file)}</span>
          {file.size ? <span>· {humanReadableFileSize(file.size)}</span> : null}
          {file.source_run ? (
            <span>
              · <FileSourceRunLink file={file} className="truncate" />
            </span>
          ) : null}
          {renderTags(file)}
        </div>
      </div>
      <div className="shrink-0 text-right text-xs text-muted-foreground">
        <div>Created {humanReadableDate(file.created_at)}</div>
        <div>Updated {humanReadableDate(file.updated_at)}</div>
      </div>
      {renderFileActions(file)}
    </div>
  );

  const renderErrorState = () => (
    <div className="rounded-md border p-6 text-center text-destructive">
      Error: {(error as Error).message}
    </div>
  );

  const renderEmptyState = () => (
    <div className="rounded-md border p-6 text-center text-muted-foreground">
      No files found.
    </div>
  );

  // Cards and rows keep the table's "deselect everything" checkbox, which the
  // table shows in its header.
  const selectionToolbar = selected.length > 0 && (
    <div className="mb-3 flex items-center gap-2 text-sm text-muted-foreground">
      <Checkbox
        aria-label="Deselect selected files"
        checked="indeterminate"
        onCheckedChange={() => setSelected([])}
      />
      {selected.length} selected
    </div>
  );

  const footer = (
    <PaginatedTableFooter
      isFetching={isFetching}
      isLoading={isLoading}
      itemLabel="files"
      onPageChange={changePage}
      onPageSizeChange={changePageSize}
      page={page}
      pageSize={pageSize}
      totalCount={totalCount}
    />
  );

  if (view === "cards") {
    return (
      <>
        {selectionToolbar}
        {isLoading ? (
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
            {new Array(pageSize).fill(null).map((_, index) => (
              <Card key={index} className="gap-3 py-4">
                <div className="flex items-center gap-2 px-4">
                  <Skeleton className="size-4 rounded" />
                  <Skeleton className="h-5 flex-1" />
                </div>
                <div className="space-y-2 px-4">
                  <Skeleton className="h-4 w-2/3" />
                  <Skeleton className="h-4 w-1/2" />
                </div>
              </Card>
            ))}
          </div>
        ) : isError ? (
          renderErrorState()
        ) : files.length ? (
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
            {files.map((file) => renderCard(file))}
          </div>
        ) : (
          renderEmptyState()
        )}
        {footer}
      </>
    );
  }

  if (view === "list") {
    return (
      <>
        {selectionToolbar}
        {isLoading ? (
          <div className="flex flex-col gap-2">
            {new Array(pageSize).fill(null).map((_, index) => (
              <div
                key={index}
                className="flex items-center gap-3 rounded-md border bg-card px-3 py-2"
              >
                <Skeleton className="size-4 rounded" />
                <div className="flex-1 space-y-1">
                  <Skeleton className="h-4 w-1/3" />
                  <Skeleton className="h-3 w-1/4" />
                </div>
                <Skeleton className="h-8 w-8" />
              </div>
            ))}
          </div>
        ) : isError ? (
          renderErrorState()
        ) : files.length ? (
          <div className="flex flex-col gap-2">
            {files.map((file) => renderListRow(file))}
          </div>
        ) : (
          renderEmptyState()
        )}
        {footer}
      </>
    );
  }

  return (
    <>
      <div className="w-full overflow-x-auto">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead className="w-12 min-w-12 max-w-12">
                {selected.length > 0 && (
                  <Checkbox
                    aria-label="Deselect selected files"
                    checked="indeterminate"
                    onCheckedChange={() => setSelected([])}
                  />
                )}
              </TableHead>
              <TableHead>{renderSortableHeading("name")}</TableHead>
              <TableHead>Run</TableHead>
              <TableHead>Tags</TableHead>
              <TableHead>{renderSortableHeading("file_type")}</TableHead>
              <TableHead>{renderSortableHeading("size")}</TableHead>
              <TableHead>{renderSortableHeading("created_at")}</TableHead>
              <TableHead>{renderSortableHeading("updated_at")}</TableHead>
              <TableHead />
            </TableRow>
          </TableHeader>
          <TableBody>
            {isLoading ? (
              new Array(pageSize).fill(null).map((_, row) => (
                <TableRow key={row}>
                  {new Array(9).fill(null).map((_, cell) => (
                    <TableCell key={cell}>
                      <Skeleton className="h-5" />
                    </TableCell>
                  ))}
                </TableRow>
              ))
            ) : isError ? (
              <TableRow>
                <TableCell colSpan={9} className="text-destructive">
                  Error: {(error as Error).message}
                </TableCell>
              </TableRow>
            ) : files.length ? (
              files.map((file) => (
                <TableRow
                  key={file.id}
                  className="cursor-pointer hover:bg-muted/50"
                  onMouseDown={(event) => {
                    if (
                      (event.target as Element).closest(
                        "button, a, input, [data-selection-cell], [data-file-actions-cell]",
                      )
                    )
                      return;
                    if (event.metaKey || event.ctrlKey || event.shiftKey) {
                      event.preventDefault();
                    }
                  }}
                  onClick={(event) => {
                    if (
                      (event.target as Element).closest(
                        "button, a, input, [data-selection-cell], [data-file-actions-cell]",
                      )
                    )
                      return;
                    if (event.metaKey || event.ctrlKey || event.shiftKey) {
                      handleSelectionClick(file, event);
                      return;
                    }
                    navigate({
                      to: "/files/$fileId",
                      params: { fileId: file.id },
                      search: { groupId: undefined },
                      resetScroll: true,
                    });
                  }}
                >
                  <TableCell
                    className="w-6 min-w-6 max-w-6"
                    data-selection-cell
                    onClick={(event) => event.stopPropagation()}
                  >
                    {canSelect(file) ? (
                      <Checkbox
                        aria-label={`Select file ${file.name}`}
                        checked={selected.includes(file.id)}
                        onClick={(event) => {
                          if (!event.shiftKey) return;
                          event.preventDefault();
                          handleSelectionClick(file, event);
                        }}
                        onCheckedChange={() => toggle(file)}
                      />
                    ) : (
                      file.is_group && <BsFolder />
                    )}
                  </TableCell>
                  <TableCell>{file.name}</TableCell>
                  <TableCell>
                    {file.source_run ? (
                      <FileSourceRunLink
                        file={file}
                        className="block max-w-56 truncate"
                      />
                    ) : (
                      <span className="text-muted-foreground">—</span>
                    )}
                  </TableCell>
                  <TableCell
                    onMouseDown={(event) => event.stopPropagation()}
                    onClick={(event) => event.stopPropagation()}
                  >
                    {file.tags?.map((tag) => (
                      <Badge
                        key={tag}
                        className="mr-1 bg-cyan-100 text-cyan-800 hover:bg-cyan-100"
                      >
                        {tag}
                      </Badge>
                    ))}
                  </TableCell>
                  <TableCell>
                    {file.is_group
                      ? `${file.file_type} (group of ${file.children?.length ?? 0})`
                      : file.file_type === "pair"
                        ? "paired-end reads"
                        : file.file_type}
                  </TableCell>
                  <TableCell>
                    {file.size ? humanReadableFileSize(file.size) : ""}
                  </TableCell>
                  <TableCell>{humanReadableDate(file.created_at)}</TableCell>
                  <TableCell>{humanReadableDate(file.updated_at)}</TableCell>
                  <TableCell
                    data-file-actions-cell
                    onMouseDown={(event) => event.stopPropagation()}
                    onClick={(event) => event.stopPropagation()}
                  >
                    <div className="flex justify-end">
                      <FileActionsMenu file={file} />
                    </div>
                  </TableCell>
                </TableRow>
              ))
            ) : (
              <TableRow>
                <TableCell colSpan={9} className="h-24 text-center">
                  No files found.
                </TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
      </div>
      {footer}
    </>
  );
}

function Files() {
  const [view, setView] = useViewMode("records");
  const [selected, setSelected] = useState<string[]>([]);
  const [selectedType, setSelectedType] = useState<string | null>(null);
  const [typeFilter, setTypeFilter] = useState("all");
  const [nameFilter, setNameFilter] = useState("");
  const [orderBy, setOrderBy] = useState("-updated_at");
  const [visibleFileIds, setVisibleFileIds] = useState<string[]>([]);
  const { data: fileTypes } = useQuery({
    queryKey: ["files", "types", "current"],
    queryFn: async () => (await FilesService.getCurrentFileTypes()).data ?? {},
  });
  const trimmedNameFilter = nameFilter.trim();
  // What the current filters match, which is what "Delete All" and "Group All"
  // act on.
  const { data: matchingFilesCount } = useQuery({
    queryKey: ["files-count", "matching", typeFilter, trimmedNameFilter],
    queryFn: async () =>
      (
        await FilesService.readFiles({
          query: {
            skip: 0,
            limit: 1,
            ...(typeFilter !== "all"
              ? { types: [typeFilter as FileTypeEnum] }
              : {}),
            ...(trimmedNameFilter ? { name: trimmedNameFilter } : {}),
          },
        })
      ).data?.count ?? 0,
  });
  return (
    <div className="w-full px-4 md:px-6 lg:px-8 xl:px-12">
      <div className="mb-2 space-y-1">
        <h1 className="pt-6 text-4xl font-bold">My Files</h1>
        <p>
          From here you can upload, download, and delete files associated with
          your account.
        </p>
      </div>
      <div className="my-4">
        <StorageStats size="md" />
      </div>
      <FileUpload dragAndDrop />
      <div className="my-4 flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
          <div className="relative w-full sm:w-[280px]">
            <Search className="absolute top-2.5 left-3 h-4 w-4 text-muted-foreground" />
            <Input
              className="pl-9"
              value={nameFilter}
              onChange={(event) => {
                setNameFilter(event.target.value);
                setSelected([]);
                setSelectedType(null);
              }}
              placeholder="Search by name"
              aria-label="Search files by name"
            />
          </div>
          <select
            className="h-9 w-full rounded-md border bg-background px-3 sm:w-[150px]"
            value={typeFilter}
            onChange={(event) => {
              setTypeFilter(event.target.value);
              setSelected([]);
              setSelectedType(null);
            }}
          >
            <option value="all">Types</option>
            {fileTypes &&
              Object.entries(fileTypes).map(
                ([key, metadata]: [string, any]) => (
                  <option key={key} value={key}>
                    {key.toUpperCase()} ({metadata.file_format})
                  </option>
                ),
              )}
          </select>
        </div>
        <div className="flex items-center gap-3 sm:justify-end">
          <div className="min-w-0 flex-1 sm:flex-none">
            <CreateGroupButton
              className="w-full sm:w-auto"
              selectedFileIds={selected}
              matchingFilters={
                typeFilter !== "all"
                  ? {
                      types: [typeFilter],
                      name: trimmedNameFilter || undefined,
                    }
                  : undefined
              }
              matchingCount={matchingFilesCount ?? 0}
              onGroupCreated={() => {
                setSelected([]);
                setSelectedType(null);
              }}
              size="md"
            />
          </div>
          <ViewModeButtons mode={view} onChange={setView} />
          <FilesActionsMenu
            selectedIds={selected}
            allCount={matchingFilesCount ?? 0}
            visibleFileIds={visibleFileIds}
            typeFilter={typeFilter}
            nameFilter={nameFilter}
            onDeleted={() => {
              setSelected([]);
              setSelectedType(null);
            }}
          />
        </div>
      </div>
      <FilesTable
        view={view}
        selected={selected}
        setSelected={setSelected}
        selectedType={selectedType}
        setSelectedType={setSelectedType}
        typeFilter={typeFilter}
        nameFilter={nameFilter}
        orderBy={orderBy}
        setOrderBy={setOrderBy}
        setVisibleFileIds={setVisibleFileIds}
      />
    </div>
  );
}

export default Files;
