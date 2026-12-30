"use client";
// Hallmark · genre: editorial-utilitarian · macrostructure: Rail-Workbench (list) · design-system: design.md · designed-as-app

import {
  DatabaseIcon,
  DownloadIcon,
  FileSearchIcon,
  LinkIcon,
  PlusIcon,
  RefreshCwIcon,
  Trash2Icon,
  UploadCloudIcon,
} from "lucide-react";
import { useRef, useState, type FormEvent, type MouseEvent } from "react";

import { ApiClientError } from "@/api/client";
import { failureMessage, responseErrorMessage } from "@/api/error-message";
import { useAdminCuratedSources, useAdminCuratedThemes } from "@/api/curated";
import {
  CURATION_IMPORT_TEMPLATE_URL,
  useAddCurationItemMutation,
  useArchiveCurationItemMutation,
  useAdminCurationCollection,
  useAdminCurationCollections,
  useCreateCurationCollectionMutation,
  useCommitCurationImportPlanMutation,
  usePreviewCurationCsvMutation,
  usePatchCurationItemMutation,
  type ActiveCurationCollectionStatus,
  type CurationCollectionVisibility,
  type CurationImportResponse,
  type CurationImportRowStatus,
} from "@/api/curations";
import { CurationQuarantinePanel } from "@/app/admin/features/curated/curation-quarantine-panel";
import { AdminOnly } from "@/components/admin-only";
import { AdminShell } from "@/components/admin-shell";
import { useConfirm } from "@/components/confirm-dialog";
import { ShellActionLabel } from "@/components/shell-action-label";
import { CopyButton } from "@/components/copy-button";
import { DetailList } from "@/components/detail-list";
import { EmptyState } from "@/components/empty-state";
import { JsonViewer } from "@/components/json-viewer";
import { SectionCard } from "@/components/section-card";
import {
  SelectableRow,
  SelectableRowDescription,
  SelectableRowGroup,
  SelectableRowTitle,
} from "@/components/selectable-row";
import { StatusBadge } from "@/components/status-badge";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { buttonVariants } from "@/components/ui/button-variants";
import { FormField } from "@/components/ui/form-field-input";
import { FormSelect } from "@/components/ui/form-select";
import { FormTextArea } from "@/components/ui/form-textarea";
import { NativeSelectOption } from "@kor-travel/ui/native-select";
import { VirtualTable } from "@kor-travel/ui/virtual-table";
import { NULL_GLYPH, formatCount, formatDateTime, shortId } from "@/lib/format";
import { withOccurrenceKeys } from "@/lib/occurrence-key";

interface CollectionFormState {
  collectionKey: string;
  themeId: string;
  sourceId: string;
  title: string;
  editionKey: string;
  description: string;
  status: ActiveCurationCollectionStatus;
  visibility: CurationCollectionVisibility;
}

interface ItemFormState {
  featureId: string;
  placeName: string;
  addressHint: string;
  externalItemId: string;
  externalComponentId: string;
  sortOrder: string;
  itemTitle: string;
  itemSummary: string;
}

const INITIAL_COLLECTION_FORM: CollectionFormState = {
  collectionKey: "",
  themeId: "",
  sourceId: "",
  title: "",
  editionKey: "",
  description: "",
  status: "draft",
  visibility: "admin_only",
};

const INITIAL_ITEM_FORM: ItemFormState = {
  featureId: "",
  placeName: "",
  addressHint: "",
  externalItemId: "",
  externalComponentId: "primary",
  sortOrder: "0",
  itemTitle: "",
  itemSummary: "",
};

function importStatusLabel(status: CurationImportRowStatus): string {
  return {
    valid: "유효",
    invalid: "형식 오류",
    unmatched: "미일치",
    review_required: "수동 검토",
    ambiguous: "후보 다수",
    imported: "반영됨",
  }[status];
}

function addressLabel(address: Record<string, unknown>): string {
  for (const key of ["road", "legal", "admin", "road_address", "address"]) {
    const value = address[key];
    if (typeof value === "string" && value.trim()) return value;
  }
  return NULL_GLYPH;
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

function useCurationCollectionsClientController() {
  const confirm = useConfirm();
  const collectionsQuery = useAdminCurationCollections({ page_size: 500 });
  const themesQuery = useAdminCuratedThemes({ limit: 500 });
  const sourcesQuery = useAdminCuratedSources({ limit: 500 });
  const createCollection = useCreateCurationCollectionMutation();
  const addItem = useAddCurationItemMutation();
  const patchItem = usePatchCurationItemMutation();
  const archiveItem = useArchiveCurationItemMutation();
  const previewImportCsv = usePreviewCurationCsvMutation();
  const commitImportPlan = useCommitCurationImportPlanMutation();
  const importCsv = {
    error: previewImportCsv.error ?? commitImportPlan.error,
    isPending: previewImportCsv.isPending || commitImportPlan.isPending,
    previewPending: previewImportCsv.isPending,
    commitPending: commitImportPlan.isPending,
  };
  const submitCollectionInFlightRef = useRef(false);
  const submitItemInFlightRef = useRef(false);

  const [selectedCollectionId, setSelectedCollectionId] = useState<
    string | null
  >(null);
  const [collectionForm, setCollectionForm] = useState<CollectionFormState>(
    INITIAL_COLLECTION_FORM,
  );
  const [itemForm, setItemForm] = useState<ItemFormState>(INITIAL_ITEM_FORM);
  const [csvFile, setCsvFile] = useState<File | null>(null);
  const [provenanceFile, setProvenanceFile] = useState<File | null>(null);
  const [importReport, setImportReport] =
    useState<CurationImportResponse | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [localError, setLocalError] = useState<string | null>(null);
  const [resolveFeatureIds, setResolveFeatureIds] = useState<
    Record<string, string>
  >({});

  const collections = collectionsQuery.data?.data.items ?? [];
  const activeCollectionId =
    selectedCollectionId ?? collections[0]?.collection_id ?? null;
  const collectionQuery = useAdminCurationCollection(activeCollectionId);
  const detail = collectionQuery.data?.data;
  const mutationError =
    createCollection.error ??
    addItem.error ??
    patchItem.error ??
    archiveItem.error ??
    importCsv.error ??
    null;

  const submitCollection = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (submitCollectionInFlightRef.current) return;
    setLocalError(null);
    setMessage(null);
    const collectionKey = collectionForm.collectionKey.trim();
    const themeId = collectionForm.themeId.trim();
    const title = collectionForm.title.trim();
    if (!collectionKey || !themeId || !title) {
      setLocalError("컬렉션 키, 제목과 기존 테마 선택은 필수입니다.");
      return;
    }
    submitCollectionInFlightRef.current = true;
    try {
      const response = await createCollection.mutateAsync({
        collection_key: collectionKey,
        theme_id: themeId,
        source_id: collectionForm.sourceId.trim() || null,
        title,
        edition_key: collectionForm.editionKey.trim(),
        description: collectionForm.description.trim() || null,
        status: collectionForm.status,
        visibility: collectionForm.visibility,
        metadata: {},
      });
      setSelectedCollectionId(response.data.collection.collection_id);
      setCollectionForm(INITIAL_COLLECTION_FORM);
      setMessage(`컬렉션 “${response.data.collection.title}”을 만들었습니다.`);
    } catch {
      // mutationError에서 API 응답을 표시한다.
    } finally {
      submitCollectionInFlightRef.current = false;
    }
  };

  const submitItem = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (submitItemInFlightRef.current) return;
    setLocalError(null);
    setMessage(null);
    if (!activeCollectionId) {
      setLocalError("먼저 컬렉션을 선택하세요.");
      return;
    }
    const featureId = itemForm.featureId.trim();
    const placeName = itemForm.placeName.trim();
    const externalItemId = itemForm.externalItemId.trim();
    const externalComponentId = itemForm.externalComponentId.trim();
    const sortOrder = Number(itemForm.sortOrder);
    if ((!featureId && !placeName) || !externalItemId || !externalComponentId) {
      setLocalError(
        "Feature ID 또는 장소명과 외부 항목 ID·구성요소 ID는 필수입니다.",
      );
      return;
    }
    if (!Number.isInteger(sortOrder) || sortOrder < 0) {
      setLocalError("정렬 순서는 0 이상의 정수여야 합니다.");
      return;
    }
    submitItemInFlightRef.current = true;
    try {
      const response = await addItem.mutateAsync({
        collectionId: activeCollectionId,
        body: {
          feature_id: featureId || null,
          place_name: placeName || null,
          address_hint: itemForm.addressHint.trim() || null,
          external_item_id: externalItemId,
          external_component_id: externalComponentId,
          status: "included",
          sort_order: sortOrder,
          item_title: itemForm.itemTitle.trim() || null,
          item_summary: itemForm.itemSummary.trim() || null,
          curation_relation: "nearby_option",
          reuse_policy: "manual_review",
          metadata: {},
        },
      });
      setItemForm(INITIAL_ITEM_FORM);
      setMessage(
        `“${response.data.feature_name ?? response.data.place_name}” 항목을 추가했습니다.`,
      );
    } catch {
      // mutationError에서 API 응답을 표시한다.
    } finally {
      submitItemInFlightRef.current = false;
    }
  };

  const previewCsv = async () => {
    if (!csvFile) {
      setLocalError("먼저 CSV 파일을 선택하세요.");
      return;
    }
    setLocalError(null);
    setMessage(null);
    try {
      setImportReport(
        await previewImportCsv.mutateAsync({
          file: csvFile,
          provenanceFile,
        }),
      );
    } catch {
      // mutationError에서 API 응답을 표시한다.
    }
  };

  const commitCsv = async () => {
    if (
      !importReport ||
      importReport.data.invalid_rows > 0 ||
      importReport.data.issues.length > 0
    )
      return;
    const removalWarning =
      importReport.data.removed > 0
        ? `CSV에 없는 기존 항목 ${importReport.data.removed}개가 제거됩니다.`
        : undefined;
    const confirmed = await confirm({
      title: `${importReport.data.rows_total}개 행을 DB에 반영할까요?`,
      description: removalWarning,
      confirmLabel: "전체 반영",
      destructive: importReport.data.removed > 0,
    });
    if (!confirmed) return;
    setLocalError(null);
    setMessage(null);
    try {
      const response = await commitImportPlan.mutateAsync({
        importPlanId: importReport.data.import_plan_id,
        planEtag: importReport.data.plan_etag,
      });
      setImportReport(response);
      setMessage(
        `CSV 반영 완료: 신규 ${response.data.inserted}개, 갱신 ${response.data.updated}개, 제거 ${response.data.removed}개`,
      );
    } catch (error) {
      if (error instanceof ApiClientError && error.status === 412) {
        setImportReport(null);
        setLocalError(
          "미리보기 이후 정본이 변경되었습니다. CSV와 출처 파일을 다시 미리보기하세요.",
        );
      }
    }
  };

  const resolveItem = async (
    curationItemId: string,
    placeName: string,
    commandEtag: string,
  ) => {
    if (!activeCollectionId) return;
    const featureId = resolveFeatureIds[curationItemId]?.trim() ?? "";
    if (!featureId) {
      setLocalError(`“${placeName}”에 연결할 Feature ID를 입력하세요.`);
      return;
    }
    setLocalError(null);
    setMessage(null);
    try {
      await patchItem.mutateAsync({
        collectionId: activeCollectionId,
        curationItemId,
        commandEtag,
        body: { feature_id: featureId },
      });
      setResolveFeatureIds((current) => {
        const next = { ...current };
        delete next[curationItemId];
        return next;
      });
      setMessage(`“${placeName}”을 Feature ${featureId}에 연결했습니다.`);
    } catch {
      // mutationError에서 API 응답을 표시한다.
    }
  };

  const removeItem = async (
    curationItemId: string,
    placeName: string,
    commandEtag: string,
  ) => {
    if (!activeCollectionId) return;
    const confirmed = await confirm({
      title: `“${placeName}” 항목을 보관할까요?`,
      description: "보관한 항목은 이 큐레이션에서 빠집니다.",
      confirmLabel: "항목 보관",
      destructive: true,
    });
    if (!confirmed) return;
    setLocalError(null);
    setMessage(null);
    try {
      await archiveItem.mutateAsync({
        collectionId: activeCollectionId,
        curationItemId,
        commandEtag,
      });
      setMessage(`“${placeName}” 항목을 보관 처리했습니다.`);
    } catch {
      // mutationError에서 API 응답을 표시한다.
    }
  };

  const downloadTemplate = async (event: MouseEvent<HTMLAnchorElement>) => {
    event.preventDefault();
    setLocalError(null);
    try {
      const response = await fetch(CURATION_IMPORT_TEMPLATE_URL, {
        credentials: "same-origin",
      });
      if (!response.ok) {
        if (response.status === 401) {
          window.location.assign(
            `/login?next=${encodeURIComponent(window.location.pathname)}`,
          );
          return;
        }
        throw new Error(
          failureMessage(
            "CSV 양식을 내려받지 못했습니다.",
            new Error(responseErrorMessage(response, await response.text())),
          ),
        );
      }
      const blobUrl = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = blobUrl;
      link.download = "kor-travel-map-curations-template.csv";
      document.body.append(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(blobUrl);
    } catch (error) {
      setLocalError(errorMessage(error));
    }
  };

  return {
    activeCollectionId,
    addItem,
    archiveItem,
    collectionForm,
    collectionQuery,
    collections,
    collectionsQuery,
    commitCsv,
    createCollection,
    csvFile,
    detail,
    downloadTemplate,
    importCsv,
    importReport,
    itemForm,
    localError,
    message,
    mutationError,
    patchItem,
    previewCsv,
    removeItem,
    resolveFeatureIds,
    resolveItem,
    setCollectionForm,
    setCsvFile,
    setImportReport,
    setProvenanceFile,
    setItemForm,
    setLocalError,
    setMessage,
    provenanceFile,
    setResolveFeatureIds,
    setSelectedCollectionId,
    sourcesQuery,
    submitCollection,
    submitItem,
    themesQuery,
  };
}

function CurationCollectionCommands({
  collectionForm,
  commitCsv,
  createCollection,
  csvFile,
  importCsv,
  importReport,
  localError,
  message,
  mutationError,
  previewCsv,
  provenanceFile,
  setCollectionForm,
  setCsvFile,
  setImportReport,
  setProvenanceFile,
  setLocalError,
  setMessage,
  sourcesQuery,
  submitCollection,
  themesQuery,
}: Pick<
  ReturnType<typeof useCurationCollectionsClientController>,
  | "collectionForm"
  | "commitCsv"
  | "createCollection"
  | "csvFile"
  | "importCsv"
  | "importReport"
  | "localError"
  | "message"
  | "mutationError"
  | "previewCsv"
  | "provenanceFile"
  | "setCollectionForm"
  | "setCsvFile"
  | "setImportReport"
  | "setLocalError"
  | "setMessage"
  | "setProvenanceFile"
  | "sourcesQuery"
  | "submitCollection"
  | "themesQuery"
>) {
  const previewImportCsvPending = importCsv.previewPending;
  const commitImportPending = importCsv.commitPending;
  // 전체 반영이 잠긴 이유를 버튼 아래 한 줄로 보여 준다(M35 — 색만으로 알리지 않는다).
  const commitDisabledReason = resolveCommitDisabledReason();
  function renderCurationCollectionCommandsState() {
    return (
      !csvFile ||
      !importReport?.data.dry_run ||
      importReport.data.invalid_rows > 0 ||
      importReport.data.issues.length > 0 ||
      importCsv.isPending
    );
  }
  function renderCurationCollectionCommandsSectionCard1() {
    return (
      <SectionCard
        description="먼저 전체 행의 Feature 매칭을 확인한 뒤 오류가 없을 때만 원자적으로 반영합니다."
        title="CSV 업로드"
      >
        <FormField
          accept=".csv,text/csv"
          label="CSV 파일"
          type="file"
          onChange={(event) => {
            setCsvFile(event.target.files?.[0] ?? null);
            setImportReport(null);
            setMessage(null);
            setLocalError(null);
          }}
        />
        <FormField
          accept=".json,application/json"
          label="Provenance JSON 파일 (공식 등대)"
          type="file"
          onChange={(event) => {
            setProvenanceFile(event.target.files?.[0] ?? null);
            setImportReport(null);
            setMessage(null);
            setLocalError(null);
          }}
        />
        {provenanceFile ? (
          <p className="text-xs text-text-secondary">
            선택한 출처 파일:{" "}
            <span className="font-mono">{provenanceFile.name}</span>
          </p>
        ) : null}
        <div className="flex flex-col gap-1">
          <div className="flex flex-wrap gap-2">
            <Button
              disabled={!csvFile || importCsv.isPending}
              disabledReason={
                !csvFile ? "CSV 파일을 먼저 선택하세요" : "처리 중입니다"
              }
              loading={previewImportCsvPending}
              type="button"
              variant="outline"
              onClick={() => void previewCsv()}
            >
              <FileSearchIcon data-icon="inline-start" />
              매칭 미리보기
            </Button>
            <Button
              disabled={renderCurationCollectionCommandsState()}
              disabledReason={commitDisabledReason}
              loading={commitImportPending}
              type="button"
              onClick={() => void commitCsv()}
            >
              <UploadCloudIcon data-icon="inline-start" />
              전체 반영
            </Button>
          </div>
          <p className="min-h-[1lh] text-2xs text-text-secondary">
            {commitDisabledReason ??
              "미리보기 결과에 오류가 없어 전체 반영할 수 있습니다."}
          </p>
        </div>
        {importReport ? <ImportReport report={importReport} /> : null}
      </SectionCard>
    );
  }
  function resolveCommitDisabledReason() {
    return !csvFile
      ? "CSV 파일을 선택하고 매칭 미리보기를 먼저 실행하세요"
      : !importReport?.data.dry_run
        ? "매칭 미리보기를 먼저 실행하세요"
        : importReport.data.invalid_rows > 0
          ? `오류 ${formatCount(importReport.data.invalid_rows)}행을 먼저 해결하세요`
          : importReport.data.issues.length > 0
            ? `파일 오류 ${formatCount(importReport.data.issues.length)}건을 먼저 해결하세요`
            : importCsv.isPending
              ? "처리 중입니다"
              : undefined;
  }
  return (
    <>
      {localError || mutationError ? (
        <Alert variant="destructive">
          <AlertTitle>작업 실패</AlertTitle>
          <AlertDescription>
            {localError ?? errorMessage(mutationError)} — 입력값을 확인한 뒤
            다시 시도하세요.
          </AlertDescription>
        </Alert>
      ) : null}
      {/* 조용한 결과 줄(role=status) — 축하 배너 대신 한 줄(M15). CSV 반영처럼 보이지 않는 bulk 결과도 여기. */}
      <p
        aria-live="polite"
        className="min-h-[1lh] text-xs text-text-secondary"
        role="status"
      >
        {message}
      </p>

      <div className="grid gap-6 xl:grid-cols-2">
        <SectionCard
          description="typed catalog에서 만든 기존 테마와 출처를 선택합니다."
          title="컬렉션 수동 생성"
        >
          <form
            className="grid gap-4 md:grid-cols-2"
            onSubmit={submitCollection}
          >
            <FormField
              required
              label="컬렉션 키"
              placeholder="tourism-100-2025-2026"
              value={collectionForm.collectionKey}
              onChange={(event) =>
                setCollectionForm((current) => ({
                  ...current,
                  collectionKey: event.target.value,
                }))
              }
            />
            <FormField
              required
              label="테마"
              list="curation-theme-options"
              placeholder="테마 ID"
              value={collectionForm.themeId}
              onChange={(event) =>
                setCollectionForm((current) => ({
                  ...current,
                  themeId: event.target.value,
                }))
              }
            />
            <datalist id="curation-theme-options">
              {(themesQuery.data?.data.items ?? []).map((theme) => (
                <option key={theme.theme_id} value={theme.theme_id}>
                  {theme.theme_name} · {theme.theme_slug}
                </option>
              ))}
            </datalist>
            <FormField
              required
              className="md:col-span-2"
              label="제목"
              placeholder="2025~2026 한국관광 100선"
              value={collectionForm.title}
              onChange={(event) =>
                setCollectionForm((current) => ({
                  ...current,
                  title: event.target.value,
                }))
              }
            />
            <FormField
              label="회차/년도"
              placeholder="2025-2026"
              value={collectionForm.editionKey}
              onChange={(event) =>
                setCollectionForm((current) => ({
                  ...current,
                  editionKey: event.target.value,
                }))
              }
            />
            <FormField
              label="출처"
              list="curation-source-options"
              placeholder="출처 ID (선택)"
              value={collectionForm.sourceId}
              onChange={(event) =>
                setCollectionForm((current) => ({
                  ...current,
                  sourceId: event.target.value,
                }))
              }
            />
            <datalist id="curation-source-options">
              {(sourcesQuery.data?.data.items ?? []).map((source) => (
                <option key={source.source_id} value={source.source_id}>
                  {source.source_name} · {source.provider}/{source.dataset_key}
                </option>
              ))}
            </datalist>
            <FormSelect
              label="상태"
              value={collectionForm.status}
              onChange={(event) =>
                setCollectionForm((current) => ({
                  ...current,
                  status: event.target.value as ActiveCurationCollectionStatus,
                }))
              }
            >
              <NativeSelectOption value="draft">초안</NativeSelectOption>
              <NativeSelectOption value="published">게시</NativeSelectOption>
            </FormSelect>
            <FormSelect
              label="공개 범위"
              value={collectionForm.visibility}
              onChange={(event) =>
                setCollectionForm((current) => ({
                  ...current,
                  visibility: event.target
                    .value as CurationCollectionVisibility,
                }))
              }
            >
              <NativeSelectOption value="admin_only">
                관리자 전용
              </NativeSelectOption>
              <NativeSelectOption value="public">공개</NativeSelectOption>
            </FormSelect>
            <FormTextArea
              className="md:col-span-2"
              label="설명"
              value={collectionForm.description}
              onChange={(event) =>
                setCollectionForm((current) => ({
                  ...current,
                  description: event.target.value,
                }))
              }
            />
            <div className="md:col-span-2">
              <Button loading={createCollection.isPending} type="submit">
                <PlusIcon data-icon="inline-start" />
                컬렉션 생성
              </Button>
            </div>
          </form>
        </SectionCard>

        {renderCurationCollectionCommandsSectionCard1()}
      </div>
    </>
  );
}

function CurationSourceCatalog({
  activeCollectionId,
  collections,
  collectionsQuery,
  setSelectedCollectionId,
}: Pick<
  ReturnType<typeof useCurationCollectionsClientController>,
  | "activeCollectionId"
  | "collections"
  | "collectionsQuery"
  | "setSelectedCollectionId"
>) {
  return (
    <>
      <SectionCard
        actions={
          <Button
            aria-label="컬렉션 목록 새로고침"
            loading={collectionsQuery.isFetching}
            size="icon-sm"
            type="button"
            variant="ghost"
            onClick={() => void collectionsQuery.refetch()}
          >
            <RefreshCwIcon />
          </Button>
        }
        description={`최대 500개 · 현재 ${collections.length}개`}
        title="컬렉션"
      >
        {collectionsQuery.isError ? (
          <Alert variant="destructive">
            <AlertTitle>목록 조회 실패</AlertTitle>
            <AlertDescription>
              {collectionsQuery.error.message}
            </AlertDescription>
          </Alert>
        ) : collections.length === 0 ? (
          <EmptyState
            description="위 폼이나 CSV 업로드로 첫 컬렉션을 만드세요."
            icon={<DatabaseIcon />}
            title="컬렉션이 없습니다"
          />
        ) : (
          <SelectableRowGroup
            aria-label="컬렉션"
            className="-mx-3"
            data-testid="curation-collection-list"
            divided
          >
            {collections.map((collection) => (
              <SelectableRow
                key={collection.collection_id}
                selected={activeCollectionId === collection.collection_id}
                trailing={<StatusBadge status={collection.status} />}
                onSelect={() =>
                  setSelectedCollectionId(collection.collection_id)
                }
              >
                <SelectableRowTitle>{collection.title}</SelectableRowTitle>
                <SelectableRowDescription>
                  {collection.theme_name} ·{" "}
                  {collection.edition_key || "회차 없음"}
                </SelectableRowDescription>
                <SelectableRowDescription className="font-mono tabular-nums">
                  {formatCount(collection.item_count)}개 ·{" "}
                  {collection.collection_key}
                </SelectableRowDescription>
              </SelectableRow>
            ))}
          </SelectableRowGroup>
        )}
      </SectionCard>
    </>
  );
}

type CurationCollectionsController = ReturnType<
  typeof useCurationCollectionsClientController
>;
type SelectedCurationCollection = NonNullable<
  CurationCollectionsController["detail"]
>;

function CurationCollectionSummary({
  detail,
}: {
  detail: SelectedCurationCollection;
}) {
  return (
    <>
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <StatusBadge status={detail.collection.status} />
        <span className="text-xs text-text-secondary">
          {detail.collection.visibility === "public"
            ? "공개 범위: 공개"
            : "공개 범위: 관리자 전용"}
        </span>
        <span className="text-xs text-text-secondary">
          · {detail.collection.theme_name}
        </span>
        {detail.collection.edition_key ? (
          <span className="text-xs text-text-secondary tabular-nums">
            · {detail.collection.edition_key}
          </span>
        ) : null}
        {detail.collection.source_name ? (
          <span className="text-xs text-text-secondary">
            · {detail.collection.source_name}
          </span>
        ) : null}
      </div>
      {detail.collection.description ? (
        <p className="text-sm text-text-secondary">
          {detail.collection.description}
        </p>
      ) : null}
      <DetailList
        columns={2}
        items={[
          {
            label: "테마",
            value: `${detail.collection.theme_slug} · ${detail.collection.theme_group}`,
          },
          {
            label: "출처 dataset",
            value: `${detail.collection.provider ?? NULL_GLYPH}/${detail.collection.dataset_key ?? NULL_GLYPH}`,
            mono: true,
          },
          {
            label: "항목",
            value: `전체 ${formatCount(detail.collection.item_count)} · 공개 가능 ${formatCount(detail.collection.public_item_count)}`,
          },
          {
            label: "감사",
            value: `생성 ${detail.collection.created_by ?? NULL_GLYPH} · 갱신 ${detail.collection.updated_by ?? NULL_GLYPH}`,
          },
          {
            label: "공식 출처",
            value: detail.collection.source_url ? (
              <a
                className="rounded-control break-all text-brand underline-offset-4 hover:text-brand-hover hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus"
                href={detail.collection.source_url}
                rel="noreferrer"
                target="_blank"
              >
                {detail.collection.source_url}
              </a>
            ) : null,
          },
        ]}
      />
      <details className="group/details">
        <summary className="inline-flex h-control-sm cursor-pointer list-none items-center gap-1 rounded-control font-mono text-xs text-text-secondary select-none hover:text-text-primary focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus [&::-webkit-details-marker]:hidden">
          <span
            aria-hidden="true"
            className="w-3 text-text-tertiary group-open/details:hidden"
          >
            +
          </span>
          <span
            aria-hidden="true"
            className="hidden w-3 text-text-tertiary group-open/details:inline"
          >
            −
          </span>
          부가 정보
        </summary>
        <div className="pt-1">
          <JsonViewer maxHeight="sm" value={detail.collection.metadata} />
        </div>
      </details>
    </>
  );
}

function CurationCollectionEditor({
  addItem,
  itemForm,
  setItemForm,
  submitItem,
}: Pick<
  ReturnType<typeof useCurationCollectionsClientController>,
  "addItem" | "itemForm" | "setItemForm" | "submitItem"
>) {
  return (
    <>
      <form
        className="grid gap-x-4 gap-y-1 border-t border-border pt-4 md:grid-cols-2"
        onSubmit={submitItem}
      >
        <div className="mb-2 md:col-span-2">
          <h3 className="text-sm font-semibold text-text-primary">
            큐레이션 항목 추가
          </h3>
          <p className="text-xs text-text-secondary">
            기존 Feature ID를 연결하거나, 아직 위치가 없는 공식 장소를 미연결
            항목으로 보존합니다.
          </p>
        </div>
        <FormField
          label="Feature ID (선택)"
          value={itemForm.featureId}
          onChange={(event) =>
            setItemForm((current) => ({
              ...current,
              featureId: event.target.value,
            }))
          }
        />
        <FormField
          label="장소명 (Feature ID가 없으면 필수)"
          value={itemForm.placeName}
          onChange={(event) =>
            setItemForm((current) => ({
              ...current,
              placeName: event.target.value,
            }))
          }
        />
        <FormField
          className="md:col-span-2"
          label="주소 힌트"
          value={itemForm.addressHint}
          onChange={(event) =>
            setItemForm((current) => ({
              ...current,
              addressHint: event.target.value,
            }))
          }
        />
        <FormField
          required
          label="외부 항목 ID"
          placeholder="공식 목록 내 식별자"
          value={itemForm.externalItemId}
          onChange={(event) =>
            setItemForm((current) => ({
              ...current,
              externalItemId: event.target.value,
            }))
          }
        />
        <FormField
          required
          label="외부 구성요소 ID"
          placeholder="primary 또는 component-01"
          value={itemForm.externalComponentId}
          onChange={(event) =>
            setItemForm((current) => ({
              ...current,
              externalComponentId: event.target.value,
            }))
          }
        />
        <FormField
          label="표시 제목"
          value={itemForm.itemTitle}
          onChange={(event) =>
            setItemForm((current) => ({
              ...current,
              itemTitle: event.target.value,
            }))
          }
        />
        <FormField
          label="정렬 순서"
          min="0"
          step="1"
          type="number"
          value={itemForm.sortOrder}
          onChange={(event) =>
            setItemForm((current) => ({
              ...current,
              sortOrder: event.target.value,
            }))
          }
        />
        <FormTextArea
          className="md:col-span-2"
          label="요약"
          value={itemForm.itemSummary}
          onChange={(event) =>
            setItemForm((current) => ({
              ...current,
              itemSummary: event.target.value,
            }))
          }
        />
        <div className="md:col-span-2">
          <Button loading={addItem.isPending} type="submit">
            <PlusIcon data-icon="inline-start" />
            항목 추가
          </Button>
        </div>
      </form>
    </>
  );
}

function CurationCollectionTable({
  archiveItem,
  detail,
  patchItem,
  removeItem,
  resolveFeatureIds,
  resolveItem,
  setResolveFeatureIds,
}: Omit<
  Pick<
    CurationCollectionsController,
    | "archiveItem"
    | "detail"
    | "patchItem"
    | "removeItem"
    | "resolveFeatureIds"
    | "resolveItem"
    | "setResolveFeatureIds"
  >,
  "detail"
> & {
  detail: SelectedCurationCollection;
}) {
  return (
    <>
      {detail.items.length === 0 ? (
        <EmptyState
          description="위 폼이나 CSV 업로드로 기존 Feature를 연결하세요."
          title="항목이 없습니다"
        />
      ) : (
        <VirtualTable
          data={detail.items}
          getRowId={(item) => String(item.curation_item_id)}
          columns={[
            {
              id: "column0",
              header: "순서",
              enableSorting: false,
              meta: { cellClassName: "text-right tabular-nums" },
              cell: ({ row: tableRow }) => {
                const item = tableRow.original;
                return <> {item.sort_order} </>;
              },
            },
            {
              id: "column1",
              header: "Feature 이름",
              enableSorting: false,
              meta: { cellClassName: "whitespace-normal" },
              cell: ({ row: tableRow }) => {
                const item = tableRow.original;
                return (
                  <>
                    <div className="flex max-w-64 flex-col gap-0.5">
                      <span className="font-medium">
                        {item.feature_name ?? item.place_name}
                      </span>
                      {item.feature_name &&
                      item.feature_name !== item.place_name ? (
                        <span className="text-2xs text-text-secondary">
                          공식 명칭 {item.place_name}
                        </span>
                      ) : null}
                      <span className="font-mono text-2xs text-text-secondary slashed-zero">
                        {item.feature_id
                          ? shortId(item.feature_id, 20)
                          : "Feature 미연결"}
                      </span>
                      <span className="text-2xs text-text-secondary">
                        {addressLabel(item.address)}
                      </span>
                      {item.address_hint ? (
                        <span className="text-2xs text-text-secondary">
                          주소 힌트 {item.address_hint}
                        </span>
                      ) : null}
                      {item.feature_kind || item.feature_category ? (
                        <span className="font-mono text-2xs text-text-secondary">
                          {item.feature_kind ?? NULL_GLYPH} ·{" "}
                          {item.feature_category ?? NULL_GLYPH}
                        </span>
                      ) : null}
                      {item.lon !== null && item.lat !== null ? (
                        <span className="font-mono text-2xs text-text-secondary tabular-nums slashed-zero">
                          {item.lon.toFixed(6)}, {item.lat.toFixed(6)}
                        </span>
                      ) : null}
                    </div>
                  </>
                );
              },
            },
            {
              id: "column2",
              header: "큐레이션 정보",
              enableSorting: false,
              meta: { cellClassName: "whitespace-normal" },
              cell: ({ row: tableRow }) => {
                const item = tableRow.original;
                return (
                  <>
                    <div className="flex max-w-72 flex-col gap-0.5">
                      <span>{item.item_title || NULL_GLYPH}</span>
                      <span className="text-2xs text-text-secondary">
                        {item.item_summary || "요약 없음"}
                      </span>
                      <details className="group/details">
                        <summary className="inline-flex cursor-pointer list-none items-center gap-1 rounded-control font-mono text-2xs text-text-secondary select-none hover:text-text-primary focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus [&::-webkit-details-marker]:hidden">
                          <span
                            aria-hidden="true"
                            className="w-3 text-text-tertiary group-open/details:hidden"
                          >
                            +
                          </span>
                          <span
                            aria-hidden="true"
                            className="hidden w-3 text-text-tertiary group-open/details:inline"
                          >
                            −
                          </span>
                          부가 정보
                        </summary>
                        <div className="mt-1 max-w-72">
                          <JsonViewer maxHeight="sm" value={item.metadata} />
                        </div>
                      </details>
                    </div>
                  </>
                );
              },
            },
            {
              id: "column3",
              header: "출처 항목",
              enableSorting: false,
              meta: { cellClassName: "whitespace-normal" },
              cell: ({ row: tableRow }) => {
                const item = tableRow.original;
                return (
                  <>
                    <div className="flex max-w-64 flex-col gap-0.5 text-2xs">
                      <span className="font-mono text-xs slashed-zero">
                        {item.external_item_id}/{item.external_component_id}
                      </span>
                      <span className="text-text-secondary">
                        {item.source_name ?? "수동 입력"} ·{" "}
                        {item.provider ?? NULL_GLYPH}/
                        {item.dataset_key ?? NULL_GLYPH}
                      </span>
                      {item.source_record_key ? (
                        <span className="font-mono break-all text-text-secondary slashed-zero">
                          {item.source_record_key}
                        </span>
                      ) : null}
                      {item.source_url ? (
                        <a
                          className="w-fit rounded-control break-all text-brand underline-offset-4 hover:text-brand-hover hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus"
                          href={item.source_url}
                          rel="noreferrer"
                          target="_blank"
                        >
                          공식 출처
                        </a>
                      ) : null}
                    </div>
                  </>
                );
              },
            },
            {
              id: "column4",
              header: "상태/관계",
              enableSorting: false,
              meta: { cellClassName: "whitespace-normal" },
              cell: ({ row: tableRow }) => {
                const item = tableRow.original;
                return (
                  <>
                    <div className="flex flex-col items-start gap-1">
                      <span className="flex flex-wrap items-center gap-1">
                        <StatusBadge status={item.status} />
                        {item.source_present ? null : (
                          <StatusBadge label="원천 누락" status="missing" />
                        )}
                      </span>
                      <span className="font-mono text-2xs text-text-secondary">
                        {item.curation_relation} · 재사용 {item.reuse_policy}
                      </span>
                      <span className="text-2xs text-text-secondary">
                        생성 {formatDateTime(item.created_at)} ·{" "}
                        {item.created_by ?? NULL_GLYPH}
                      </span>
                      <span className="text-2xs text-text-secondary">
                        갱신 {formatDateTime(item.updated_at)} ·{" "}
                        {item.updated_by ?? NULL_GLYPH}
                      </span>
                    </div>
                  </>
                );
              },
            },
            {
              id: "column5",
              header: "작업",
              enableSorting: false,
              meta: { cellClassName: "whitespace-normal" },
              cell: ({ row: tableRow }) => {
                const item = tableRow.original;
                return (
                  <>
                    <div className="flex min-w-56 flex-col gap-2">
                      {item.feature_id ? null : (
                        <div className="flex flex-col gap-1">
                          <FormField
                            aria-label={`${item.place_name} 연결할 Feature ID`}
                            label="연결할 Feature ID"
                            labelClassName="sr-only"
                            placeholder="Feature ID"
                            reserveMessage={false}
                            size="sm"
                            value={
                              resolveFeatureIds[item.curation_item_id] ?? ""
                            }
                            onChange={(event) =>
                              setResolveFeatureIds((current) => ({
                                ...current,
                                [item.curation_item_id]: event.target.value,
                              }))
                            }
                          />
                          <div>
                            <Button
                              disabled={patchItem.isPending}
                              disabledReason="다른 연결이 진행 중입니다"
                              loading={
                                patchItem.isPending &&
                                patchItem.variables?.curationItemId ===
                                  item.curation_item_id
                              }
                              size="sm"
                              type="button"
                              variant="outline"
                              onClick={() =>
                                void resolveItem(
                                  item.curation_item_id,
                                  item.place_name,
                                  item.command_etag,
                                )
                              }
                            >
                              <LinkIcon data-icon="inline-start" />
                              Feature 연결
                            </Button>
                          </div>
                        </div>
                      )}
                      <div>
                        <AdminOnly>
                          <Button
                            disabled={archiveItem.isPending}
                            disabledReason="다른 보관 처리가 진행 중입니다"
                            loading={
                              archiveItem.isPending &&
                              archiveItem.variables?.curationItemId ===
                                item.curation_item_id
                            }
                            size="sm"
                            type="button"
                            variant="destructive"
                            onClick={() =>
                              void removeItem(
                                item.curation_item_id,
                                item.place_name,
                                item.command_etag,
                              )
                            }
                          >
                            <Trash2Icon data-icon="inline-start" />
                            항목 보관
                          </Button>
                        </AdminOnly>
                      </div>
                    </div>
                  </>
                );
              },
            },
          ]}
        />
      )}
    </>
  );
}

function CurationCollectionWorkspace({
  addItem,
  archiveItem,
  collectionQuery,
  detail,
  itemForm,
  patchItem,
  removeItem,
  resolveFeatureIds,
  resolveItem,
  setItemForm,
  setResolveFeatureIds,
  submitItem,
}: Pick<
  ReturnType<typeof useCurationCollectionsClientController>,
  | "addItem"
  | "archiveItem"
  | "collectionQuery"
  | "detail"
  | "itemForm"
  | "patchItem"
  | "removeItem"
  | "resolveFeatureIds"
  | "resolveItem"
  | "setItemForm"
  | "setResolveFeatureIds"
  | "submitItem"
>) {
  return (
    <>
      <SectionCard
        description={
          detail
            ? `${detail.collection.collection_key} · 갱신 ${formatDateTime(detail.collection.updated_at)}`
            : "왼쪽에서 컬렉션을 선택하세요."
        }
        title={detail?.collection.title ?? "컬렉션 상세"}
      >
        {collectionQuery.isError ? (
          <Alert variant="destructive">
            <AlertTitle>상세 조회 실패</AlertTitle>
            <AlertDescription>{collectionQuery.error.message}</AlertDescription>
          </Alert>
        ) : detail ? (
          <div className="space-y-6" data-testid="curation-collection-detail">
            <CurationCollectionSummary detail={detail} />
            <CurationCollectionEditor
              addItem={addItem}
              itemForm={itemForm}
              setItemForm={setItemForm}
              submitItem={submitItem}
            />

            <CurationCollectionTable
              archiveItem={archiveItem}
              detail={detail}
              patchItem={patchItem}
              removeItem={removeItem}
              resolveFeatureIds={resolveFeatureIds}
              resolveItem={resolveItem}
              setResolveFeatureIds={setResolveFeatureIds}
            />
          </div>
        ) : (
          <EmptyState title="컬렉션을 선택하세요" />
        )}
      </SectionCard>
    </>
  );
}

function CurationCollectionCatalog({
  activeCollectionId,
  addItem,
  archiveItem,
  collectionQuery,
  collections,
  collectionsQuery,
  detail,
  itemForm,
  patchItem,
  removeItem,
  resolveFeatureIds,
  resolveItem,
  setItemForm,
  setResolveFeatureIds,
  setSelectedCollectionId,
  submitItem,
}: Pick<
  ReturnType<typeof useCurationCollectionsClientController>,
  | "activeCollectionId"
  | "addItem"
  | "archiveItem"
  | "collectionQuery"
  | "collections"
  | "collectionsQuery"
  | "detail"
  | "itemForm"
  | "patchItem"
  | "removeItem"
  | "resolveFeatureIds"
  | "resolveItem"
  | "setItemForm"
  | "setResolveFeatureIds"
  | "setSelectedCollectionId"
  | "submitItem"
>) {
  return (
    <>
      <div className="grid gap-6 xl:grid-cols-[var(--rail)_minmax(0,1fr)]">
        <CurationSourceCatalog
          activeCollectionId={activeCollectionId}
          collections={collections}
          collectionsQuery={collectionsQuery}
          setSelectedCollectionId={setSelectedCollectionId}
        />

        <CurationCollectionWorkspace
          addItem={addItem}
          archiveItem={archiveItem}
          collectionQuery={collectionQuery}
          detail={detail}
          itemForm={itemForm}
          patchItem={patchItem}
          removeItem={removeItem}
          resolveFeatureIds={resolveFeatureIds}
          resolveItem={resolveItem}
          setItemForm={setItemForm}
          setResolveFeatureIds={setResolveFeatureIds}
          submitItem={submitItem}
        />
      </div>
    </>
  );
}

function CurationCollectionsClientView({
  activeCollectionId,
  addItem,
  archiveItem,
  collectionForm,
  collectionQuery,
  collections,
  collectionsQuery,
  commitCsv,
  createCollection,
  csvFile,
  detail,
  downloadTemplate,
  importCsv,
  importReport,
  itemForm,
  localError,
  message,
  mutationError,
  patchItem,
  previewCsv,
  provenanceFile,
  removeItem,
  resolveFeatureIds,
  resolveItem,
  setCollectionForm,
  setCsvFile,
  setImportReport,
  setProvenanceFile,
  setItemForm,
  setLocalError,
  setMessage,
  setResolveFeatureIds,
  setSelectedCollectionId,
  sourcesQuery,
  submitCollection,
  submitItem,
  themesQuery,
}: ReturnType<typeof useCurationCollectionsClientController>) {
  return (
    <AdminShell
      actions={
        <a
          className={buttonVariants({ variant: "outline" })}
          download
          href={CURATION_IMPORT_TEMPLATE_URL}
          onClick={(event) => void downloadTemplate(event)}
        >
          <DownloadIcon data-icon="inline-start" />
          <ShellActionLabel>CSV 양식 다운로드</ShellActionLabel>
        </a>
      }
      description="테마·회차별 컬렉션을 만들고 기존 Feature에 여러 큐레이션 정보를 연결합니다."
      title="큐레이션 관리"
    >
      <div className="space-y-6">
        <CurationCollectionCommands
          collectionForm={collectionForm}
          commitCsv={commitCsv}
          createCollection={createCollection}
          csvFile={csvFile}
          importCsv={importCsv}
          importReport={importReport}
          localError={localError}
          message={message}
          mutationError={mutationError}
          previewCsv={previewCsv}
          provenanceFile={provenanceFile}
          setCollectionForm={setCollectionForm}
          setCsvFile={setCsvFile}
          setImportReport={setImportReport}
          setLocalError={setLocalError}
          setMessage={setMessage}
          setProvenanceFile={setProvenanceFile}
          sourcesQuery={sourcesQuery}
          submitCollection={submitCollection}
          themesQuery={themesQuery}
        />

        <CurationCollectionCatalog
          activeCollectionId={activeCollectionId}
          addItem={addItem}
          archiveItem={archiveItem}
          collectionQuery={collectionQuery}
          collections={collections}
          collectionsQuery={collectionsQuery}
          detail={detail}
          itemForm={itemForm}
          patchItem={patchItem}
          removeItem={removeItem}
          resolveFeatureIds={resolveFeatureIds}
          resolveItem={resolveItem}
          setItemForm={setItemForm}
          setResolveFeatureIds={setResolveFeatureIds}
          setSelectedCollectionId={setSelectedCollectionId}
          submitItem={submitItem}
        />

        <CurationQuarantinePanel />
      </div>
    </AdminShell>
  );
}

export function CurationCollectionsClient() {
  const controller = useCurationCollectionsClientController();
  return <CurationCollectionsClientView {...controller} />;
}

function ImportReport({ report }: { report: CurationImportResponse }) {
  const { data } = report;
  return (
    <div className="space-y-3" data-testid="curation-import-report">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-text-secondary tabular-nums">
        <StatusBadge
          label={data.dry_run ? "미리보기" : "반영 결과"}
          status={data.invalid_rows === 0 ? "ok" : "invalid"}
        />
        <span>전체 {data.rows_total}</span>
        <span className="text-success">유효 {data.valid_rows}</span>
        <span
          className={
            data.invalid_rows > 0 ? "font-medium text-destructive" : undefined
          }
        >
          오류 {data.invalid_rows}
        </span>
        <span
          className={
            data.unresolved_rows > 0 ? "font-medium text-warning" : undefined
          }
        >
          미연결 {data.unresolved_rows}
        </span>
        <span>
          {data.dry_run ? "신규 예정" : "신규"} {data.inserted}
        </span>
        <span>
          {data.dry_run ? "갱신 예정" : "갱신"} {data.updated}
        </span>
        <span
          className={
            data.removed > 0 ? "font-medium text-destructive" : undefined
          }
        >
          {data.dry_run ? "제거 예정" : "제거"} {data.removed}
        </span>
      </div>
      {data.removals.length > 0 ? (
        <Alert variant="destructive">
          <AlertTitle>
            CSV에 없는 기존 항목 {data.removals.length}개가 제거됩니다
          </AlertTitle>
          <AlertDescription>
            <ul className="mt-2 max-h-64 list-disc space-y-1 overflow-auto pl-4">
              {data.removals.map((item) => (
                <li key={item.curation_item_id}>
                  <span className="font-medium">{item.title}</span> ·{" "}
                  {item.place_name}
                  {" · "}
                  <span className="font-mono text-xs">
                    {item.external_item_id}
                  </span>
                  <span className="font-mono text-xs">
                    /{item.external_component_id}
                  </span>
                  {item.feature_id ? (
                    <span className="font-mono text-xs">
                      {" "}
                      · {item.feature_id}
                    </span>
                  ) : (
                    " · Feature 미연결"
                  )}
                </li>
              ))}
            </ul>
          </AlertDescription>
        </Alert>
      ) : null}
      {data.issues.length > 0 ? (
        <Alert variant="destructive">
          <AlertTitle>파일 오류</AlertTitle>
          <AlertDescription>
            <ul className="list-disc space-y-1 pl-4">
              {withOccurrenceKeys(data.issues, (issue) =>
                JSON.stringify([
                  issue.code,
                  issue.row_number ?? "file",
                  issue.column,
                  issue.message,
                ]),
              ).map(({ key, value: issue }) => (
                <li key={key}>
                  {issue.row_number ? `${issue.row_number}행 · ` : ""}
                  {issue.column ? `${issue.column} · ` : ""}
                  {issue.message}
                </li>
              ))}
            </ul>
          </AlertDescription>
        </Alert>
      ) : null}
      <VirtualTable
        data={data.items}
        getRowId={(row) =>
          JSON.stringify([
            row.row_number,
            row.source_item_key,
            row.source_component_key,
          ])
        }
        columns={[
          {
            id: "column0",
            header: "행",
            enableSorting: false,
            meta: { cellClassName: "text-right tabular-nums" },
            cell: ({ row: tableRow }) => {
              const row = tableRow.original;
              return <> {row.row_number} </>;
            },
          },
          {
            id: "column1",
            header: "상태",
            enableSorting: false,
            cell: ({ row: tableRow }) => {
              const row = tableRow.original;
              return (
                <>
                  <StatusBadge
                    label={importStatusLabel(row.status)}
                    status={row.status}
                  />
                </>
              );
            },
          },
          {
            id: "column2",
            header: "컬렉션/장소",
            enableSorting: false,
            meta: { cellClassName: "whitespace-normal" },
            cell: ({ row: tableRow }) => {
              const row = tableRow.original;
              return (
                <>
                  <div className="flex max-w-64 flex-col gap-0.5">
                    <span className="font-medium">{row.title}</span>
                    <span className="text-2xs text-text-secondary">
                      {row.collection_key} ·{" "}
                      {row.place_name || row.source_item_key}
                    </span>
                    <span className="font-mono text-2xs text-text-secondary slashed-zero">
                      {row.source_item_key}/{row.source_component_key}
                    </span>
                  </div>
                </>
              );
            },
          },
          {
            id: "column3",
            header: "Feature 매칭",
            enableSorting: false,
            meta: { cellClassName: "whitespace-normal" },
            cell: ({ row: tableRow }) => {
              const row = tableRow.original;
              return (
                <>
                  <div className="flex max-w-72 flex-col gap-1">
                    {row.resolved_feature_id ? (
                      <span className="font-mono text-xs slashed-zero">
                        {row.resolved_feature_id}
                      </span>
                    ) : null}
                    {row.candidates.map((candidate) => (
                      <div
                        className="flex flex-col text-2xs"
                        key={candidate.feature_id}
                      >
                        <span className="font-medium text-text-primary">
                          {candidate.name}
                        </span>
                        <span className="flex items-start gap-1">
                          <code className="font-mono break-all slashed-zero">
                            {candidate.feature_id}
                          </code>
                          <CopyButton
                            label={`${candidate.name} 후보 Feature ID`}
                            value={candidate.feature_id}
                          />
                        </span>
                        <span className="text-text-secondary">
                          {addressLabel(candidate.address)}
                        </span>
                      </div>
                    ))}
                    {!row.resolved_feature_id && row.candidates.length === 0 ? (
                      <span className="text-text-tertiary">{NULL_GLYPH}</span>
                    ) : null}
                  </div>
                </>
              );
            },
          },
          {
            id: "column4",
            header: "문제",
            enableSorting: false,
            meta: { cellClassName: "whitespace-normal" },
            cell: ({ row: tableRow }) => {
              const row = tableRow.original;
              return (
                <>
                  <ul className="flex max-w-72 flex-col gap-1 text-2xs text-destructive">
                    {withOccurrenceKeys(row.issues, (issue) =>
                      JSON.stringify([issue.code, issue.column, issue.message]),
                    ).map(({ key, value: issue }) => (
                      <li key={key}>
                        {issue.column ? `${issue.column}: ` : ""}
                        {issue.message}
                      </li>
                    ))}
                  </ul>
                </>
              );
            },
          },
        ]}
      />
    </div>
  );
}
