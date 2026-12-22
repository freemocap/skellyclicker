import { baseApi as api } from "./base";
export const addTagTypes = [
  "projects",
  "settings",
  "groups",
  "calibration",
  "videos",
  "labels",
  "imports",
  "datasets",
  "backends",
  "models",
  "inference",
  "runs",
  "jobs",
  "fs",
  "meta",
] as const;
const injectedRtkApi = api
  .enhanceEndpoints({
    addTagTypes,
  })
  .injectEndpoints({
    endpoints: (build) => ({
      recentProjects: build.query<
        RecentProjectsApiResponse,
        RecentProjectsApiArg
      >({
        query: () => ({ url: `/api/projects/recent` }),
        providesTags: ["projects"],
      }),
      createProject: build.mutation<
        CreateProjectApiResponse,
        CreateProjectApiArg
      >({
        query: (queryArg) => ({
          url: `/api/projects`,
          method: "POST",
          body: queryArg.createProjectRequest,
        }),
        invalidatesTags: ["projects"],
      }),
      openProject: build.mutation<OpenProjectApiResponse, OpenProjectApiArg>({
        query: (queryArg) => ({
          url: `/api/projects/open`,
          method: "POST",
          body: queryArg.openProjectRequest,
        }),
        invalidatesTags: ["projects"],
      }),
      closeProject: build.mutation<CloseProjectApiResponse, CloseProjectApiArg>(
        {
          query: () => ({ url: `/api/projects/close`, method: "POST" }),
          invalidatesTags: ["projects"],
        },
      ),
      getProject: build.query<GetProjectApiResponse, GetProjectApiArg>({
        query: () => ({ url: `/api/project` }),
        providesTags: ["projects"],
      }),
      patchProject: build.mutation<PatchProjectApiResponse, PatchProjectApiArg>(
        {
          query: (queryArg) => ({
            url: `/api/project`,
            method: "PATCH",
            body: queryArg.patchProjectRequest,
          }),
          invalidatesTags: ["projects"],
        },
      ),
      getSkeleton: build.query<GetSkeletonApiResponse, GetSkeletonApiArg>({
        query: () => ({ url: `/api/project/skeleton` }),
        providesTags: ["projects"],
      }),
      putSkeleton: build.mutation<PutSkeletonApiResponse, PutSkeletonApiArg>({
        query: (queryArg) => ({
          url: `/api/project/skeleton`,
          method: "PUT",
          body: queryArg.skeleton,
        }),
        invalidatesTags: ["projects"],
      }),
      getUserSettings: build.query<
        GetUserSettingsApiResponse,
        GetUserSettingsApiArg
      >({
        query: () => ({ url: `/api/settings/user` }),
        providesTags: ["settings"],
      }),
      putUserSettings: build.mutation<
        PutUserSettingsApiResponse,
        PutUserSettingsApiArg
      >({
        query: (queryArg) => ({
          url: `/api/settings/user`,
          method: "PUT",
          body: queryArg.userSettings,
        }),
        invalidatesTags: ["settings"],
      }),
      getAuthorSuggestion: build.query<
        GetAuthorSuggestionApiResponse,
        GetAuthorSuggestionApiArg
      >({
        query: () => ({ url: `/api/settings/author-suggestion` }),
        providesTags: ["settings"],
      }),
      getUserState: build.query<GetUserStateApiResponse, GetUserStateApiArg>({
        query: () => ({ url: `/api/state/user` }),
        providesTags: ["settings"],
      }),
      patchUserState: build.mutation<
        PatchUserStateApiResponse,
        PatchUserStateApiArg
      >({
        query: (queryArg) => ({
          url: `/api/state/user`,
          method: "PATCH",
          body: queryArg.body,
        }),
        invalidatesTags: ["settings"],
      }),
      getSession: build.query<GetSessionApiResponse, GetSessionApiArg>({
        query: () => ({ url: `/api/session` }),
        providesTags: ["settings"],
      }),
      patchSession: build.mutation<PatchSessionApiResponse, PatchSessionApiArg>(
        {
          query: (queryArg) => ({
            url: `/api/session`,
            method: "PATCH",
            body: queryArg.sessionPatch,
          }),
          invalidatesTags: ["settings"],
        },
      ),
      listGroups: build.query<ListGroupsApiResponse, ListGroupsApiArg>({
        query: (queryArg) => ({
          url: `/api/groups`,
          params: {
            tag: queryArg.tag,
            include_removed: queryArg.includeRemoved,
          },
        }),
        providesTags: ["groups"],
      }),
      createGroup: build.mutation<CreateGroupApiResponse, CreateGroupApiArg>({
        query: (queryArg) => ({
          url: `/api/groups`,
          method: "POST",
          body: queryArg.createGroupRequest,
        }),
        invalidatesTags: ["groups"],
      }),
      getGroup: build.query<GetGroupApiResponse, GetGroupApiArg>({
        query: (queryArg) => ({ url: `/api/groups/${queryArg.groupId}` }),
        providesTags: ["groups"],
      }),
      patchGroup: build.mutation<PatchGroupApiResponse, PatchGroupApiArg>({
        query: (queryArg) => ({
          url: `/api/groups/${queryArg.groupId}`,
          method: "PATCH",
          body: queryArg.patchGroupRequest,
        }),
        invalidatesTags: ["groups"],
      }),
      deleteGroup: build.mutation<DeleteGroupApiResponse, DeleteGroupApiArg>({
        query: (queryArg) => ({
          url: `/api/groups/${queryArg.groupId}`,
          method: "DELETE",
          params: {
            data: queryArg.data,
          },
        }),
        invalidatesTags: ["groups"],
      }),
      addVideos: build.mutation<AddVideosApiResponse, AddVideosApiArg>({
        query: (queryArg) => ({
          url: `/api/groups/${queryArg.groupId}/videos`,
          method: "POST",
          body: queryArg.addVideosRequest,
        }),
        invalidatesTags: ["groups"],
      }),
      removeVideo: build.mutation<RemoveVideoApiResponse, RemoveVideoApiArg>({
        query: (queryArg) => ({
          url: `/api/groups/${queryArg.groupId}/videos/${queryArg.videoId}`,
          method: "DELETE",
          params: {
            data: queryArg.data,
          },
        }),
        invalidatesTags: ["groups"],
      }),
      getCalibration: build.query<
        GetCalibrationApiResponse,
        GetCalibrationApiArg
      >({
        query: (queryArg) => ({
          url: `/api/groups/${queryArg.groupId}/calibration`,
        }),
        providesTags: ["calibration"],
      }),
      importCalibration: build.mutation<
        ImportCalibrationApiResponse,
        ImportCalibrationApiArg
      >({
        query: (queryArg) => ({
          url: `/api/groups/${queryArg.groupId}/calibration`,
          method: "POST",
          body: queryArg.importCalibrationRequest,
        }),
        invalidatesTags: ["calibration"],
      }),
      deleteCalibration: build.mutation<
        DeleteCalibrationApiResponse,
        DeleteCalibrationApiArg
      >({
        query: (queryArg) => ({
          url: `/api/groups/${queryArg.groupId}/calibration`,
          method: "DELETE",
        }),
        invalidatesTags: ["calibration"],
      }),
      setCalibrationAssignment: build.mutation<
        SetCalibrationAssignmentApiResponse,
        SetCalibrationAssignmentApiArg
      >({
        query: (queryArg) => ({
          url: `/api/groups/${queryArg.groupId}/calibration/assignment`,
          method: "PUT",
          body: queryArg.setAssignmentRequest,
        }),
        invalidatesTags: ["calibration"],
      }),
      testCalibrationAssignment: build.mutation<
        TestCalibrationAssignmentApiResponse,
        TestCalibrationAssignmentApiArg
      >({
        query: (queryArg) => ({
          url: `/api/groups/${queryArg.groupId}/calibration/match-test`,
          method: "POST",
        }),
        invalidatesTags: ["calibration"],
      }),
      getMomentGeometry: build.query<
        GetMomentGeometryApiResponse,
        GetMomentGeometryApiArg
      >({
        query: (queryArg) => ({
          url: `/api/groups/${queryArg.groupId}/geometry/moment`,
          params: {
            frame: queryArg.frame,
          },
        }),
        providesTags: ["calibration"],
      }),
      acceptProjections: build.mutation<
        AcceptProjectionsApiResponse,
        AcceptProjectionsApiArg
      >({
        query: (queryArg) => ({
          url: `/api/groups/${queryArg.groupId}/geometry/accept-projections`,
          method: "POST",
          body: queryArg.acceptProjectionsRequest,
        }),
        invalidatesTags: ["calibration"],
      }),
      getReprojectionQa: build.query<
        GetReprojectionQaApiResponse,
        GetReprojectionQaApiArg
      >({
        query: (queryArg) => ({
          url: `/api/groups/${queryArg.groupId}/geometry/qa`,
          params: {
            limit: queryArg.limit,
          },
        }),
        providesTags: ["calibration"],
      }),
      getVideo: build.query<GetVideoApiResponse, GetVideoApiArg>({
        query: (queryArg) => ({ url: `/api/videos/${queryArg.videoId}` }),
        providesTags: ["videos"],
      }),
      patchVideo: build.mutation<PatchVideoApiResponse, PatchVideoApiArg>({
        query: (queryArg) => ({
          url: `/api/videos/${queryArg.videoId}`,
          method: "PATCH",
          body: queryArg.patchVideoRequest,
        }),
        invalidatesTags: ["videos"],
      }),
      getIndex: build.query<GetIndexApiResponse, GetIndexApiArg>({
        query: (queryArg) => ({ url: `/api/videos/${queryArg.videoId}/index` }),
        providesTags: ["videos"],
      }),
      relinkVideos: build.mutation<RelinkVideosApiResponse, RelinkVideosApiArg>(
        {
          query: (queryArg) => ({
            url: `/api/videos/relink`,
            method: "POST",
            body: queryArg.relinkRequest,
          }),
          invalidatesTags: ["videos"],
        },
      ),
      relinkReport: build.query<RelinkReportApiResponse, RelinkReportApiArg>({
        query: (queryArg) => ({
          url: `/api/videos/relink/${queryArg.jobId}/report`,
        }),
        providesTags: ["videos"],
      }),
      getLabels: build.query<GetLabelsApiResponse, GetLabelsApiArg>({
        query: (queryArg) => ({
          url: `/api/labels`,
          params: {
            video_id: queryArg.videoId,
            start: queryArg.start,
            stop: queryArg.stop,
          },
        }),
        providesTags: ["labels"],
      }),
      getMoment: build.query<GetMomentApiResponse, GetMomentApiArg>({
        query: (queryArg) => ({
          url: `/api/labels/moment`,
          params: {
            group_id: queryArg.groupId,
            frame: queryArg.frame,
          },
        }),
        providesTags: ["labels"],
      }),
      putObservations: build.mutation<
        PutObservationsApiResponse,
        PutObservationsApiArg
      >({
        query: (queryArg) => ({
          url: `/api/labels/observations`,
          method: "PUT",
          body: queryArg.putObservationsRequest,
        }),
        invalidatesTags: ["labels"],
      }),
      clearObservations: build.mutation<
        ClearObservationsApiResponse,
        ClearObservationsApiArg
      >({
        query: (queryArg) => ({
          url: `/api/labels/observations`,
          method: "DELETE",
          body: queryArg.clearObservationsRequest,
        }),
        invalidatesTags: ["labels"],
      }),
      putFrameStatus: build.mutation<
        PutFrameStatusApiResponse,
        PutFrameStatusApiArg
      >({
        query: (queryArg) => ({
          url: `/api/labels/frames/${queryArg.videoId}/${queryArg.frameIndex}`,
          method: "PUT",
          body: queryArg.frameStatusRequest,
        }),
        invalidatesTags: ["labels"],
      }),
      putFrameStatuses: build.mutation<
        PutFrameStatusesApiResponse,
        PutFrameStatusesApiArg
      >({
        query: (queryArg) => ({
          url: `/api/labels/frames`,
          method: "PUT",
          body: queryArg.putFrameStatusesRequest,
        }),
        invalidatesTags: ["labels"],
      }),
      listFrames: build.query<ListFramesApiResponse, ListFramesApiArg>({
        query: (queryArg) => ({
          url: `/api/labels/frames`,
          params: {
            group_id: queryArg.groupId,
            status: queryArg.status,
            keypoint_missing: queryArg.keypointMissing,
          },
        }),
        providesTags: ["labels"],
      }),
      getProgress: build.query<GetProgressApiResponse, GetProgressApiArg>({
        query: (queryArg) => ({
          url: `/api/labels/progress`,
          params: {
            group_id: queryArg.groupId,
          },
        }),
        providesTags: ["labels"],
      }),
      getQueue: build.query<GetQueueApiResponse, GetQueueApiArg>({
        query: (queryArg) => ({
          url: `/api/labels/queue`,
          params: {
            group_id: queryArg.groupId,
          },
        }),
        providesTags: ["labels"],
      }),
      updateQueue: build.mutation<UpdateQueueApiResponse, UpdateQueueApiArg>({
        query: (queryArg) => ({
          url: `/api/labels/queue`,
          method: "POST",
          body: queryArg.queueUpdate,
          params: {
            group_id: queryArg.groupId,
          },
        }),
        invalidatesTags: ["labels"],
      }),
      undo: build.mutation<UndoApiResponse, UndoApiArg>({
        query: (queryArg) => ({
          url: `/api/groups/${queryArg.groupId}/undo`,
          method: "POST",
          params: {
            confirm: queryArg.confirm,
          },
        }),
        invalidatesTags: ["labels"],
      }),
      redo: build.mutation<RedoApiResponse, RedoApiArg>({
        query: (queryArg) => ({
          url: `/api/groups/${queryArg.groupId}/redo`,
          method: "POST",
        }),
        invalidatesTags: ["labels"],
      }),
      groupSessions: build.query<GroupSessionsApiResponse, GroupSessionsApiArg>(
        {
          query: (queryArg) => ({
            url: `/api/groups/${queryArg.groupId}/sessions`,
          }),
          providesTags: ["labels"],
        },
      ),
      revertSession: build.mutation<
        RevertSessionApiResponse,
        RevertSessionApiArg
      >({
        query: (queryArg) => ({
          url: `/api/groups/${queryArg.groupId}/sessions/${queryArg.sessionId}/revert`,
          method: "POST",
          body: queryArg.revertRequest,
        }),
        invalidatesTags: ["labels"],
      }),
      importLegacyCsv: build.mutation<
        ImportLegacyCsvApiResponse,
        ImportLegacyCsvApiArg
      >({
        query: (queryArg) => ({
          url: `/api/imports/legacy-csv`,
          method: "POST",
          body: queryArg.legacyImportRequest,
        }),
        invalidatesTags: ["imports"],
      }),
      importReport: build.query<ImportReportApiResponse, ImportReportApiArg>({
        query: (queryArg) => ({ url: `/api/imports/${queryArg.jobId}/report` }),
        providesTags: ["imports"],
      }),
      importDlcProject: build.mutation<
        ImportDlcProjectApiResponse,
        ImportDlcProjectApiArg
      >({
        query: (queryArg) => ({
          url: `/api/imports/dlc`,
          method: "POST",
          body: queryArg.dlcImportRequest,
        }),
        invalidatesTags: ["imports"],
      }),
      dlcImportReport: build.query<
        DlcImportReportApiResponse,
        DlcImportReportApiArg
      >({
        query: (queryArg) => ({
          url: `/api/imports/dlc/${queryArg.jobId}/report`,
        }),
        providesTags: ["imports"],
      }),
      listDatasets: build.query<ListDatasetsApiResponse, ListDatasetsApiArg>({
        query: () => ({ url: `/api/datasets` }),
        providesTags: ["datasets"],
      }),
      createDataset: build.mutation<
        CreateDatasetApiResponse,
        CreateDatasetApiArg
      >({
        query: (queryArg) => ({
          url: `/api/datasets`,
          method: "POST",
          body: queryArg.createSnapshotRequest,
        }),
        invalidatesTags: ["datasets"],
      }),
      getDataset: build.query<GetDatasetApiResponse, GetDatasetApiArg>({
        query: (queryArg) => ({ url: `/api/datasets/${queryArg.snapshotId}` }),
        providesTags: ["datasets"],
      }),
      exportDataset: build.mutation<
        ExportDatasetApiResponse,
        ExportDatasetApiArg
      >({
        query: (queryArg) => ({
          url: `/api/datasets/${queryArg.snapshotId}/exports`,
          method: "POST",
          body: queryArg.startExportRequest,
        }),
        invalidatesTags: ["datasets"],
      }),
      getDatasetExport: build.query<
        GetDatasetExportApiResponse,
        GetDatasetExportApiArg
      >({
        query: (queryArg) => ({
          url: `/api/datasets/${queryArg.snapshotId}/exports/${queryArg.backend}`,
        }),
        providesTags: ["datasets"],
      }),
      reviewDatasetExport: build.query<
        ReviewDatasetExportApiResponse,
        ReviewDatasetExportApiArg
      >({
        query: (queryArg) => ({
          url: `/api/datasets/${queryArg.snapshotId}/exports/${queryArg.backend}/review`,
          params: {
            offset: queryArg.offset,
            limit: queryArg.limit,
            split: queryArg.split,
          },
        }),
        providesTags: ["datasets"],
      }),
      datasetExportFile: build.query<
        DatasetExportFileApiResponse,
        DatasetExportFileApiArg
      >({
        query: (queryArg) => ({
          url: `/api/datasets/${queryArg.snapshotId}/exports/${queryArg.backend}/files/${queryArg.path}`,
        }),
        providesTags: ["datasets"],
      }),
      listBackends: build.query<ListBackendsApiResponse, ListBackendsApiArg>({
        query: () => ({ url: `/api/backends` }),
        providesTags: ["backends"],
      }),
      getBackendEnv: build.query<GetBackendEnvApiResponse, GetBackendEnvApiArg>(
        {
          query: (queryArg) => ({ url: `/api/backends/${queryArg.name}` }),
          providesTags: ["backends"],
        },
      ),
      installBackendEnv: build.mutation<
        InstallBackendEnvApiResponse,
        InstallBackendEnvApiArg
      >({
        query: (queryArg) => ({
          url: `/api/backends/${queryArg.name}/install`,
          method: "POST",
          body: queryArg.installEnvRequest,
        }),
        invalidatesTags: ["backends"],
      }),
      useExistingBackendEnv: build.mutation<
        UseExistingBackendEnvApiResponse,
        UseExistingBackendEnvApiArg
      >({
        query: (queryArg) => ({
          url: `/api/backends/${queryArg.name}/use-existing`,
          method: "POST",
          body: queryArg.useExistingEnvRequest,
        }),
        invalidatesTags: ["backends"],
      }),
      checkBackendEnv: build.mutation<
        CheckBackendEnvApiResponse,
        CheckBackendEnvApiArg
      >({
        query: (queryArg) => ({
          url: `/api/backends/${queryArg.name}/check`,
          method: "POST",
        }),
        invalidatesTags: ["backends"],
      }),
      removeBackendEnv: build.mutation<
        RemoveBackendEnvApiResponse,
        RemoveBackendEnvApiArg
      >({
        query: (queryArg) => ({
          url: `/api/backends/${queryArg.name}/env`,
          method: "DELETE",
        }),
        invalidatesTags: ["backends"],
      }),
      listModels: build.query<ListModelsApiResponse, ListModelsApiArg>({
        query: () => ({ url: `/api/models` }),
        providesTags: ["models"],
      }),
      createModel: build.mutation<CreateModelApiResponse, CreateModelApiArg>({
        query: (queryArg) => ({
          url: `/api/models`,
          method: "POST",
          body: queryArg.createModelRequest,
        }),
        invalidatesTags: ["models"],
      }),
      getModel: build.query<GetModelApiResponse, GetModelApiArg>({
        query: (queryArg) => ({ url: `/api/models/${queryArg.modelId}` }),
        providesTags: ["models"],
      }),
      renameModel: build.mutation<RenameModelApiResponse, RenameModelApiArg>({
        query: (queryArg) => ({
          url: `/api/models/${queryArg.modelId}`,
          method: "PATCH",
          body: queryArg.renameModelRequest,
        }),
        invalidatesTags: ["models"],
      }),
      listInferenceSessions: build.query<
        ListInferenceSessionsApiResponse,
        ListInferenceSessionsApiArg
      >({
        query: () => ({ url: `/api/inference/sessions` }),
        providesTags: ["inference"],
      }),
      startInferenceSession: build.mutation<
        StartInferenceSessionApiResponse,
        StartInferenceSessionApiArg
      >({
        query: (queryArg) => ({
          url: `/api/inference/sessions`,
          method: "POST",
          body: queryArg.startSessionRequest,
        }),
        invalidatesTags: ["inference"],
      }),
      stopInferenceSession: build.mutation<
        StopInferenceSessionApiResponse,
        StopInferenceSessionApiArg
      >({
        query: (queryArg) => ({
          url: `/api/inference/sessions/${queryArg.runId}`,
          method: "DELETE",
        }),
        invalidatesTags: ["inference"],
      }),
      queryPredictions: build.mutation<
        QueryPredictionsApiResponse,
        QueryPredictionsApiArg
      >({
        query: (queryArg) => ({
          url: `/api/predictions/query`,
          method: "POST",
          body: queryArg.predictionsQuery,
        }),
        invalidatesTags: ["inference"],
      }),
      startBackgroundPrediction: build.mutation<
        StartBackgroundPredictionApiResponse,
        StartBackgroundPredictionApiArg
      >({
        query: (queryArg) => ({
          url: `/api/inference/background`,
          method: "POST",
          body: queryArg.backgroundRequest,
        }),
        invalidatesTags: ["inference"],
      }),
      predictionSummary: build.query<
        PredictionSummaryApiResponse,
        PredictionSummaryApiArg
      >({
        query: (queryArg) => ({
          url: `/api/predictions/summary`,
          params: {
            run_id: queryArg.runId,
            video_id: queryArg.videoId,
            min_confidence: queryArg.minConfidence,
          },
        }),
        providesTags: ["inference"],
      }),
      predictionCoverage: build.query<
        PredictionCoverageApiResponse,
        PredictionCoverageApiArg
      >({
        query: (queryArg) => ({
          url: `/api/predictions/coverage`,
          params: {
            run_id: queryArg.runId,
          },
        }),
        providesTags: ["inference"],
      }),
      exportRunPredictions: build.mutation<
        ExportRunPredictionsApiResponse,
        ExportRunPredictionsApiArg
      >({
        query: (queryArg) => ({
          url: `/api/predictions/export`,
          method: "POST",
          body: queryArg.exportPredictionsRequest,
        }),
        invalidatesTags: ["inference"],
      }),
      suggestFrames: build.mutation<
        SuggestFramesApiResponse,
        SuggestFramesApiArg
      >({
        query: (queryArg) => ({
          url: `/api/inference/suggestions`,
          method: "POST",
          body: queryArg.suggestRequest,
        }),
        invalidatesTags: ["inference"],
      }),
      predictedFrames: build.query<
        PredictedFramesApiResponse,
        PredictedFramesApiArg
      >({
        query: (queryArg) => ({
          url: `/api/predictions/frames`,
          params: {
            run_id: queryArg.runId,
            video_id: queryArg.videoId,
          },
        }),
        providesTags: ["inference"],
      }),
      acceptPredictions: build.mutation<
        AcceptPredictionsApiResponse,
        AcceptPredictionsApiArg
      >({
        query: (queryArg) => ({
          url: `/api/predictions/accept`,
          method: "POST",
          body: queryArg.acceptRequest,
        }),
        invalidatesTags: ["inference"],
      }),
      getTrainingConfig: build.query<
        GetTrainingConfigApiResponse,
        GetTrainingConfigApiArg
      >({
        query: (queryArg) => ({
          url: `/api/backends/${queryArg.name}/training-config`,
        }),
        providesTags: ["runs"],
      }),
      preflightRun: build.mutation<PreflightRunApiResponse, PreflightRunApiArg>(
        {
          query: (queryArg) => ({
            url: `/api/runs/preflight`,
            method: "POST",
            body: queryArg.startRunRequest,
          }),
          invalidatesTags: ["runs"],
        },
      ),
      listRuns: build.query<ListRunsApiResponse, ListRunsApiArg>({
        query: () => ({ url: `/api/runs` }),
        providesTags: ["runs"],
      }),
      startRun: build.mutation<StartRunApiResponse, StartRunApiArg>({
        query: (queryArg) => ({
          url: `/api/runs`,
          method: "POST",
          body: queryArg.startRunRequest,
        }),
        invalidatesTags: ["runs"],
      }),
      getRun: build.query<GetRunApiResponse, GetRunApiArg>({
        query: (queryArg) => ({ url: `/api/runs/${queryArg.runId}` }),
        providesTags: ["runs"],
      }),
      getRunMetrics: build.query<GetRunMetricsApiResponse, GetRunMetricsApiArg>(
        {
          query: (queryArg) => ({
            url: `/api/runs/${queryArg.runId}/metrics`,
            params: {
              after_seq: queryArg.afterSeq,
            },
          }),
          providesTags: ["runs"],
        },
      ),
      getRunLog: build.query<GetRunLogApiResponse, GetRunLogApiArg>({
        query: (queryArg) => ({
          url: `/api/runs/${queryArg.runId}/log`,
          params: {
            lines: queryArg.lines,
          },
        }),
        providesTags: ["runs"],
      }),
      cancelRun: build.mutation<CancelRunApiResponse, CancelRunApiArg>({
        query: (queryArg) => ({
          url: `/api/runs/${queryArg.runId}/cancel`,
          method: "POST",
        }),
        invalidatesTags: ["runs"],
      }),
      listJobs: build.query<ListJobsApiResponse, ListJobsApiArg>({
        query: (queryArg) => ({
          url: `/api/jobs`,
          params: {
            state_filter: queryArg.stateFilter,
          },
        }),
        providesTags: ["jobs"],
      }),
      getJob: build.query<GetJobApiResponse, GetJobApiArg>({
        query: (queryArg) => ({ url: `/api/jobs/${queryArg.jobId}` }),
        providesTags: ["jobs"],
      }),
      cancelJob: build.mutation<CancelJobApiResponse, CancelJobApiArg>({
        query: (queryArg) => ({
          url: `/api/jobs/${queryArg.jobId}/cancel`,
          method: "POST",
        }),
        invalidatesTags: ["jobs"],
      }),
      jobLog: build.query<JobLogApiResponse, JobLogApiArg>({
        query: (queryArg) => ({ url: `/api/jobs/${queryArg.jobId}/log` }),
        providesTags: ["jobs"],
      }),
      browse: build.query<BrowseApiResponse, BrowseApiArg>({
        query: (queryArg) => ({
          url: `/api/fs/browse`,
          params: {
            path: queryArg.path,
            show: queryArg.show,
            hidden: queryArg.hidden,
          },
        }),
        providesTags: ["fs"],
      }),
      getDebugReport: build.query<
        GetDebugReportApiResponse,
        GetDebugReportApiArg
      >({
        query: () => ({ url: `/api/debug` }),
        providesTags: ["meta"],
      }),
      health: build.query<HealthApiResponse, HealthApiArg>({
        query: () => ({ url: `/api/health` }),
        providesTags: ["meta"],
      }),
    }),
    overrideExisting: false,
  });
export { injectedRtkApi as api };
export type RecentProjectsApiResponse =
  /** status 200 Successful Response */ RecentProject[];
export type RecentProjectsApiArg = void;
export type CreateProjectApiResponse =
  /** status 201 Successful Response */ ProjectInfo;
export type CreateProjectApiArg = {
  createProjectRequest: CreateProjectRequest;
};
export type OpenProjectApiResponse =
  /** status 200 Successful Response */ ProjectInfo;
export type OpenProjectApiArg = {
  openProjectRequest: OpenProjectRequest;
};
export type CloseProjectApiResponse = unknown;
export type CloseProjectApiArg = void;
export type GetProjectApiResponse =
  /** status 200 Successful Response */ ProjectInfo;
export type GetProjectApiArg = void;
export type PatchProjectApiResponse =
  /** status 200 Successful Response */ ProjectInfo;
export type PatchProjectApiArg = {
  patchProjectRequest: PatchProjectRequest;
};
export type GetSkeletonApiResponse =
  /** status 200 Successful Response */ Skeleton;
export type GetSkeletonApiArg = void;
export type PutSkeletonApiResponse =
  /** status 200 Successful Response */ SkeletonUpdate;
export type PutSkeletonApiArg = {
  skeleton: Skeleton;
};
export type GetUserSettingsApiResponse =
  /** status 200 Successful Response */ UserSettings;
export type GetUserSettingsApiArg = void;
export type PutUserSettingsApiResponse =
  /** status 200 Successful Response */ UserSettings;
export type PutUserSettingsApiArg = {
  userSettings: UserSettings;
};
export type GetAuthorSuggestionApiResponse =
  /** status 200 Successful Response */ AuthorSuggestion;
export type GetAuthorSuggestionApiArg = void;
export type GetUserStateApiResponse =
  /** status 200 Successful Response */ UserState;
export type GetUserStateApiArg = void;
export type PatchUserStateApiResponse =
  /** status 200 Successful Response */ UserState;
export type PatchUserStateApiArg = {
  body: {
    [key: string]: any;
  };
};
export type GetSessionApiResponse =
  /** status 200 Successful Response */ SessionRecord;
export type GetSessionApiArg = void;
export type PatchSessionApiResponse =
  /** status 200 Successful Response */ SessionRecord;
export type PatchSessionApiArg = {
  sessionPatch: SessionPatch;
};
export type ListGroupsApiResponse =
  /** status 200 Successful Response */ GroupSummary[];
export type ListGroupsApiArg = {
  tag?: string[];
  includeRemoved?: boolean;
};
export type CreateGroupApiResponse =
  /** status 201 Successful Response */ GroupSummary;
export type CreateGroupApiArg = {
  createGroupRequest: CreateGroupRequest;
};
export type GetGroupApiResponse =
  /** status 200 Successful Response */ GroupSummary;
export type GetGroupApiArg = {
  groupId: string;
};
export type PatchGroupApiResponse =
  /** status 200 Successful Response */ GroupSummary;
export type PatchGroupApiArg = {
  groupId: string;
  patchGroupRequest: PatchGroupRequest;
};
export type DeleteGroupApiResponse = unknown;
export type DeleteGroupApiArg = {
  groupId: string;
  data?: "ignore" | "delete";
};
export type AddVideosApiResponse =
  /** status 202 Successful Response */ AddVideosResponse;
export type AddVideosApiArg = {
  groupId: string;
  addVideosRequest: AddVideosRequest;
};
export type RemoveVideoApiResponse = unknown;
export type RemoveVideoApiArg = {
  groupId: string;
  videoId: string;
  data?: "ignore" | "delete";
};
export type GetCalibrationApiResponse =
  /** status 200 Successful Response */ CalibrationInfo | null;
export type GetCalibrationApiArg = {
  groupId: string;
};
export type ImportCalibrationApiResponse =
  /** status 201 Successful Response */ CalibrationInfo;
export type ImportCalibrationApiArg = {
  groupId: string;
  importCalibrationRequest: ImportCalibrationRequest;
};
export type DeleteCalibrationApiResponse = unknown;
export type DeleteCalibrationApiArg = {
  groupId: string;
};
export type SetCalibrationAssignmentApiResponse =
  /** status 200 Successful Response */ CalibrationInfo;
export type SetCalibrationAssignmentApiArg = {
  groupId: string;
  setAssignmentRequest: SetAssignmentRequest;
};
export type TestCalibrationAssignmentApiResponse =
  /** status 200 Successful Response */ MatchTestResponse;
export type TestCalibrationAssignmentApiArg = {
  groupId: string;
};
export type GetMomentGeometryApiResponse =
  /** status 200 Successful Response */ MomentGeometryResponse;
export type GetMomentGeometryApiArg = {
  groupId: string;
  frame: number;
};
export type AcceptProjectionsApiResponse =
  /** status 200 Successful Response */ AcceptProjectionsResponse;
export type AcceptProjectionsApiArg = {
  groupId: string;
  acceptProjectionsRequest: AcceptProjectionsRequest;
};
export type GetReprojectionQaApiResponse =
  /** status 200 Successful Response */ GroupReprojectionQa;
export type GetReprojectionQaApiArg = {
  groupId: string;
  limit?: number;
};
export type GetVideoApiResponse = /** status 200 Successful Response */ Video;
export type GetVideoApiArg = {
  videoId: string;
};
export type PatchVideoApiResponse = /** status 200 Successful Response */ Video;
export type PatchVideoApiArg = {
  videoId: string;
  patchVideoRequest: PatchVideoRequest;
};
export type GetIndexApiResponse =
  /** status 200 Successful Response */ IndexSummary;
export type GetIndexApiArg = {
  videoId: string;
};
export type RelinkVideosApiResponse =
  /** status 202 Successful Response */ RelinkStarted;
export type RelinkVideosApiArg = {
  relinkRequest: RelinkRequest;
};
export type RelinkReportApiResponse =
  /** status 200 Successful Response */ RelinkReport;
export type RelinkReportApiArg = {
  jobId: string;
};
export type GetLabelsApiResponse =
  /** status 200 Successful Response */ LabelsResponse;
export type GetLabelsApiArg = {
  videoId: string;
  start?: number;
  stop?: number | null;
};
export type GetMomentApiResponse =
  /** status 200 Successful Response */ MomentResponse;
export type GetMomentApiArg = {
  groupId: string;
  frame: number;
};
export type PutObservationsApiResponse =
  /** status 200 Successful Response */ ActionResponse;
export type PutObservationsApiArg = {
  putObservationsRequest: PutObservationsRequest;
};
export type ClearObservationsApiResponse =
  /** status 200 Successful Response */ ActionResponse;
export type ClearObservationsApiArg = {
  clearObservationsRequest: ClearObservationsRequest;
};
export type PutFrameStatusApiResponse =
  /** status 200 Successful Response */ ActionResponse;
export type PutFrameStatusApiArg = {
  videoId: string;
  frameIndex: number;
  frameStatusRequest: FrameStatusRequest;
};
export type PutFrameStatusesApiResponse =
  /** status 200 Successful Response */ ActionResponse;
export type PutFrameStatusesApiArg = {
  putFrameStatusesRequest: PutFrameStatusesRequest;
};
export type ListFramesApiResponse =
  /** status 200 Successful Response */ FrameSummary[];
export type ListFramesApiArg = {
  groupId: string;
  status?: ("in_progress" | "complete" | "skipped" | "flagged")[];
  keypointMissing?: string | null;
};
export type GetProgressApiResponse =
  /** status 200 Successful Response */ VideoProgress[];
export type GetProgressApiArg = {
  groupId: string;
};
export type GetQueueApiResponse =
  /** status 200 Successful Response */ QueueEntry[];
export type GetQueueApiArg = {
  groupId: string;
};
export type UpdateQueueApiResponse =
  /** status 200 Successful Response */ ActionResponse;
export type UpdateQueueApiArg = {
  groupId: string;
  queueUpdate: QueueUpdate;
};
export type UndoApiResponse =
  /** status 200 Successful Response */ ActionResponse;
export type UndoApiArg = {
  groupId: string;
  confirm?: boolean;
};
export type RedoApiResponse =
  /** status 200 Successful Response */ ActionResponse;
export type RedoApiArg = {
  groupId: string;
};
export type GroupSessionsApiResponse =
  /** status 200 Successful Response */ SessionSummary[];
export type GroupSessionsApiArg = {
  groupId: string;
};
export type RevertSessionApiResponse =
  /** status 200 Successful Response */ RevertReport;
export type RevertSessionApiArg = {
  groupId: string;
  sessionId: string;
  revertRequest: RevertRequest;
};
export type ImportLegacyCsvApiResponse =
  /** status 202 Successful Response */ ImportStarted;
export type ImportLegacyCsvApiArg = {
  legacyImportRequest: LegacyImportRequest;
};
export type ImportReportApiResponse =
  /** status 200 Successful Response */ LegacyImportReport;
export type ImportReportApiArg = {
  jobId: string;
};
export type ImportDlcProjectApiResponse =
  /** status 202 Successful Response */ ImportStarted;
export type ImportDlcProjectApiArg = {
  dlcImportRequest: DlcImportRequest;
};
export type DlcImportReportApiResponse =
  /** status 200 Successful Response */ DlcImportReport;
export type DlcImportReportApiArg = {
  jobId: string;
};
export type ListDatasetsApiResponse =
  /** status 200 Successful Response */ SnapshotSummary[];
export type ListDatasetsApiArg = void;
export type CreateDatasetApiResponse =
  /** status 201 Successful Response */ SnapshotSummary;
export type CreateDatasetApiArg = {
  createSnapshotRequest: CreateSnapshotRequest;
};
export type GetDatasetApiResponse =
  /** status 200 Successful Response */ SnapshotDetail;
export type GetDatasetApiArg = {
  snapshotId: string;
};
export type ExportDatasetApiResponse =
  /** status 202 Successful Response */ ExportStarted;
export type ExportDatasetApiArg = {
  snapshotId: string;
  startExportRequest: StartExportRequest;
};
export type GetDatasetExportApiResponse =
  /** status 200 Successful Response */ ExportSummary;
export type GetDatasetExportApiArg = {
  snapshotId: string;
  backend: string;
};
export type ReviewDatasetExportApiResponse =
  /** status 200 Successful Response */ ReviewPage;
export type ReviewDatasetExportApiArg = {
  snapshotId: string;
  backend: string;
  offset?: number;
  limit?: number;
  split?: ("train" | "val" | "test") | null;
};
export type DatasetExportFileApiResponse =
  /** status 200 Successful Response */ Blob;
export type DatasetExportFileApiArg = {
  snapshotId: string;
  backend: string;
  path: string;
};
export type ListBackendsApiResponse =
  /** status 200 Successful Response */ EnvStatus[];
export type ListBackendsApiArg = void;
export type GetBackendEnvApiResponse =
  /** status 200 Successful Response */ EnvStatus;
export type GetBackendEnvApiArg = {
  name: string;
};
export type InstallBackendEnvApiResponse =
  /** status 202 Successful Response */ EnvJobStarted;
export type InstallBackendEnvApiArg = {
  name: string;
  installEnvRequest: InstallEnvRequest;
};
export type UseExistingBackendEnvApiResponse =
  /** status 202 Successful Response */ EnvJobStarted;
export type UseExistingBackendEnvApiArg = {
  name: string;
  useExistingEnvRequest: UseExistingEnvRequest;
};
export type CheckBackendEnvApiResponse =
  /** status 202 Successful Response */ EnvJobStarted;
export type CheckBackendEnvApiArg = {
  name: string;
};
export type RemoveBackendEnvApiResponse =
  /** status 200 Successful Response */ EnvStatus;
export type RemoveBackendEnvApiArg = {
  name: string;
};
export type ListModelsApiResponse =
  /** status 200 Successful Response */ ModelInfo[];
export type ListModelsApiArg = void;
export type CreateModelApiResponse =
  /** status 201 Successful Response */ ModelInfo;
export type CreateModelApiArg = {
  createModelRequest: CreateModelRequest;
};
export type GetModelApiResponse =
  /** status 200 Successful Response */ ModelInfo;
export type GetModelApiArg = {
  modelId: string;
};
export type RenameModelApiResponse =
  /** status 200 Successful Response */ ModelInfo;
export type RenameModelApiArg = {
  modelId: string;
  renameModelRequest: RenameModelRequest;
};
export type ListInferenceSessionsApiResponse =
  /** status 200 Successful Response */ SessionInfo[];
export type ListInferenceSessionsApiArg = void;
export type StartInferenceSessionApiResponse =
  /** status 202 Successful Response */ SessionInfo;
export type StartInferenceSessionApiArg = {
  startSessionRequest: StartSessionRequest;
};
export type StopInferenceSessionApiResponse = unknown;
export type StopInferenceSessionApiArg = {
  runId: string;
};
export type QueryPredictionsApiResponse =
  /** status 200 Successful Response */ PredictionsResponse;
export type QueryPredictionsApiArg = {
  predictionsQuery: PredictionsQuery;
};
export type StartBackgroundPredictionApiResponse =
  /** status 202 Successful Response */ Job;
export type StartBackgroundPredictionApiArg = {
  backgroundRequest: BackgroundRequest;
};
export type PredictionSummaryApiResponse =
  /** status 200 Successful Response */ PredictionSummary;
export type PredictionSummaryApiArg = {
  runId: string;
  videoId: string;
  minConfidence?: number;
};
export type PredictionCoverageApiResponse =
  /** status 200 Successful Response */ VideoCoverage[];
export type PredictionCoverageApiArg = {
  runId: string;
};
export type ExportRunPredictionsApiResponse =
  /** status 202 Successful Response */ ExportStarted2;
export type ExportRunPredictionsApiArg = {
  exportPredictionsRequest: ExportPredictionsRequest;
};
export type SuggestFramesApiResponse =
  /** status 200 Successful Response */ SuggestResponse;
export type SuggestFramesApiArg = {
  suggestRequest: SuggestRequest;
};
export type PredictedFramesApiResponse =
  /** status 200 Successful Response */ number[];
export type PredictedFramesApiArg = {
  runId: string;
  videoId: string;
};
export type AcceptPredictionsApiResponse =
  /** status 200 Successful Response */ AcceptResponse;
export type AcceptPredictionsApiArg = {
  acceptRequest: AcceptRequest;
};
export type GetTrainingConfigApiResponse =
  /** status 200 Successful Response */ TrainingConfigInfo;
export type GetTrainingConfigApiArg = {
  name: string;
};
export type PreflightRunApiResponse =
  /** status 200 Successful Response */ HealthWarning[];
export type PreflightRunApiArg = {
  startRunRequest: StartRunRequest;
};
export type ListRunsApiResponse =
  /** status 200 Successful Response */ RunRecord[];
export type ListRunsApiArg = void;
export type StartRunApiResponse =
  /** status 202 Successful Response */ RunStarted;
export type StartRunApiArg = {
  startRunRequest: StartRunRequest;
};
export type GetRunApiResponse = /** status 200 Successful Response */ RunRecord;
export type GetRunApiArg = {
  runId: string;
};
export type GetRunMetricsApiResponse =
  /** status 200 Successful Response */ MetricPoint[];
export type GetRunMetricsApiArg = {
  runId: string;
  afterSeq?: number;
};
export type GetRunLogApiResponse =
  /** status 200 Successful Response */ string[];
export type GetRunLogApiArg = {
  runId: string;
  lines?: number;
};
export type CancelRunApiResponse =
  /** status 200 Successful Response */ RunRecord;
export type CancelRunApiArg = {
  runId: string;
};
export type ListJobsApiResponse = /** status 200 Successful Response */ Job[];
export type ListJobsApiArg = {
  stateFilter?:
    ("queued" | "running" | "succeeded" | "failed" | "cancelled") | null;
};
export type GetJobApiResponse = /** status 200 Successful Response */ Job;
export type GetJobApiArg = {
  jobId: string;
};
export type CancelJobApiResponse = /** status 200 Successful Response */ Job;
export type CancelJobApiArg = {
  jobId: string;
};
export type JobLogApiResponse = unknown;
export type JobLogApiArg = {
  jobId: string;
};
export type BrowseApiResponse = /** status 200 Successful Response */ FsListing;
export type BrowseApiArg = {
  path?: string | null;
  show?: "folders" | "videos" | "all";
  hidden?: boolean;
};
export type GetDebugReportApiResponse =
  /** status 200 Successful Response */ DebugReport;
export type GetDebugReportApiArg = void;
export type HealthApiResponse = /** status 200 Successful Response */ Health;
export type HealthApiArg = void;
export type RecentProject = {
  path: string;
  exists: boolean;
};
export type ErrorBody = {
  code: string;
  message: string;
  details?: {
    [key: string]: any;
  };
};
export type ErrorResponse = {
  error: ErrorBody;
};
export type Keypoint = {
  keypoint_id: string;
  name: string;
  color?: string | null;
  order: number;
  archived?: boolean;
};
export type Skeleton = {
  keypoints?: Keypoint[];
  edges?: [string, string][];
  symmetry_pairs?: [string, string][];
  bbox_classes?: string[];
};
export type ProjectSettings = {
  default_backend?: string;
  require_author?: boolean;
  reprojection_threshold_px?: number;
};
export type SessionRecord = {
  session_id: string;
  started_at: string;
  ended_at?: string | null;
  label?: string;
  author?: string | null;
  app_version: string;
};
export type ProjectInfo = {
  path: string;
  project_id: string;
  name: string;
  created_at: string;
  schema_version: number;
  skeleton: Skeleton;
  settings: ProjectSettings;
  video_root_hints: string[];
  session: SessionRecord | null;
};
export type CreateProjectRequest = {
  path: string;
  name: string;
  skeleton?: Skeleton | null;
  keypoint_names?: string[] | null;
  settings?: ProjectSettings | null;
};
export type OpenProjectRequest = {
  path: string;
  session_label?: string;
};
export type PatchProjectRequest = {
  name?: string | null;
  settings?: ProjectSettings | null;
  video_root_hints?: string[] | null;
};
export type SkeletonUpdate = {
  skeleton: Skeleton;
  stale_complete_frames: number;
};
export type DefaultPaths = {
  projects_root?: string | null;
  recordings_root?: string | null;
  exports_root?: string | null;
  start_in_last_used?: boolean;
};
export type UserSettings = {
  author?: string | null;
  keybindings?: {
    [key: string]: string[];
  };
  display?: {
    [key: string]: any;
  };
  environments?: {
    [key: string]: string;
  };
  default_paths?: DefaultPaths;
};
export type AuthorSuggestion = {
  author: string | null;
};
export type ProjectPosition = {
  last_group_id?: string | null;
  last_video_id?: string | null;
  last_frame_index?: number | null;
  last_run_id?: string | null;
  last_training_config?: string | null;
};
export type UserState = {
  recent_projects?: string[];
  last_dirs?: {
    [key: string]: string;
  };
  projects?: {
    [key: string]: ProjectPosition;
  };
  author_asked?: boolean;
};
export type SessionPatch = {
  label: string;
};
export type SyncInfo = {
  method?: "frame_index" | "offsets" | "timestamps";
  offsets?: {
    [key: string]: number;
  };
  timestamps_path?: string | null;
};
export type VideoGroup = {
  group_id?: string;
  name: string;
  kind: "single" | "synchronized" | "unsynchronized";
  video_ids?: string[];
  tags?: string[];
  include_in_datasets?: boolean;
  notes?: string;
  calibration_id?: string | null;
  sync?: SyncInfo | null;
  allow_length_mismatch?: boolean;
  removed_at?: string | null;
};
export type Video = {
  video_id?: string;
  group_id: string;
  camera_id?: string | null;
  path: string;
  media?: "video" | "images";
  fingerprint: string;
  width: number;
  height: number;
  frame_count: number;
  fps_nominal: number | null;
  is_vfr?: boolean;
  codec: string;
  rotation?: number;
  index_status?: "pending" | "indexing" | "ready" | "error";
  index_warnings?: string[];
  removed_at?: string | null;
  include_in_datasets?: boolean;
};
export type GroupSummary = {
  group: VideoGroup;
  videos: Video[];
  removed_videos: Video[];
  problems: string[];
  missing_video_ids: string[];
  shared_frame_range: [number, number] | null;
  labeled_frames: number;
  complete_frames: number;
};
export type CreateGroupRequest = {
  name?: string | null;
  kind: "single" | "synchronized" | "unsynchronized";
  tags?: string[];
  sync?: SyncInfo | null;
  allow_length_mismatch?: boolean;
};
export type PatchGroupRequest = {
  name?: string | null;
  tags?: string[] | null;
  notes?: string | null;
  include_in_datasets?: boolean | null;
  kind?: ("single" | "synchronized" | "unsynchronized") | null;
  sync?: SyncInfo | null;
  allow_length_mismatch?: boolean | null;
};
export type ErrorInfo = {
  code: string;
  message: string;
  details?: {
    [key: string]: any;
  };
  traceback?: string | null;
};
export type Job = {
  job_id: string;
  kind:
    | "index"
    | "verify"
    | "import"
    | "relink"
    | "sample"
    | "export"
    | "train"
    | "evaluate"
    | "predict_batch"
    | "env_install"
    | "proxy";
  state?: "queued" | "running" | "succeeded" | "failed" | "cancelled";
  progress?: number | null;
  message?: string;
  created_at: string;
  started_at?: string | null;
  finished_at?: string | null;
  params?: {
    [key: string]: any;
  };
  result?: {
    [key: string]: any;
  } | null;
  error?: ErrorInfo | null;
};
export type AddVideosResponse = {
  job: Job;
  videos: Video[];
};
export type AddVideosRequest = {
  paths: string[];
  camera_ids?: (string | null)[] | null;
  previous_data?: "ask" | "restore" | "start_fresh";
};
export type CameraModel = {
  camera_id: string;
  name: string;
  image_size: [number, number];
  K: number[][];
  dist: number[];
  model?: "pinhole";
  R: number[][];
  t: number[];
};
export type CalibrationView = {
  video_id: string;
  camera_id: string | null;
  state: "calibrated" | "none" | "needs_match" | "size_mismatch";
  rescale: boolean;
  matched_by: ("name" | "user" | "test") | null;
  camera: CameraModel | null;
};
export type CalibrationInfo = {
  calibration_id: string;
  source_path: string;
  source_format: "freemocap" | "freemocap_anipose" | "anipose";
  units: "mm" | "m" | "arbitrary";
  imported_at: string;
  reprojection_error_px: number | null;
  cameras: CameraModel[];
  views: CalibrationView[];
  unassigned_cameras: string[];
  active: boolean;
};
export type ImportCalibrationRequest = {
  path: string;
};
export type AssignmentChoice = {
  camera_id: string;
  rescale?: boolean;
  matched_by?: "user" | "test";
};
export type SetAssignmentRequest = {
  assignment: {
    [key: string]: AssignmentChoice | null;
  };
};
export type AssignmentCandidate = {
  assignment: {
    [key: string]: string;
  };
  rescaled: string[];
  median_error_px: number | null;
  mean_error_px: number | null;
  points: number;
  failed_points: number;
};
export type MatchTestResponse = {
  candidates: AssignmentCandidate[];
  ambiguous: boolean;
};
export type ViewGeometryOut = {
  video_id: string;
  frame_index: number;
  has_observation: boolean;
  independent: boolean;
  projection: [number, number] | null;
  outside: boolean;
  error_px: number | null;
  loo_error_px: number | null;
  others_error_px: number | null;
  suspect: boolean;
};
export type KeypointGeometryOut = {
  keypoint_id: string;
  point: [number, number, number] | null;
  independent_views: number;
  views: ViewGeometryOut[];
};
export type MomentGeometryResponse = {
  frame: number;
  calibrated: string[];
  threshold_px: number;
  keypoints: KeypointGeometryOut[];
};
export type AcceptProjectionsResponse = {
  action_id: string | null;
  action: string | null;
  lines: number;
  changed: {
    [key: string]: any;
  }[];
  accepted: number;
  skipped_existing: number;
};
export type AcceptProjectionsRequest = {
  frame: number;
  video_ids?: string[] | null;
  keypoint_ids?: string[] | null;
};
export type KeypointErrorStats = {
  keypoint_id: string;
  count: number;
  median_px: number;
  p95_px: number;
  max_px: number;
  over_threshold: number;
  bins: number[];
  overflow: number;
};
export type PointErrorOut = {
  video_id: string;
  frame_index: number;
  shared_index: number;
  keypoint_id: string;
  error_px: number;
  suspect: boolean;
};
export type GroupReprojectionQa = {
  threshold_px: number;
  median_error_px: number | null;
  labels: number;
  points: number;
  moments: number;
  calibrated_views: number;
  over_threshold: number;
  histogram_max_px: number;
  by_keypoint: KeypointErrorStats[];
  outliers: PointErrorOut[];
};
export type PatchVideoRequest = {
  include_in_datasets?: boolean | null;
  camera_id?: string | null;
};
export type IndexSummary = {
  frame_count: number;
  is_vfr: boolean;
  keyframes: number;
  mean_keyframe_spacing: number | null;
  method: string;
  verified: boolean;
  time_base: string;
  duration_s: number;
  index_version: string;
  warnings: string[];
};
export type RelinkStarted = {
  job: Job;
};
export type RelinkRequest = {
  paths?: {
    [key: string]: string;
  };
  roots?: string[];
  dry_run?: boolean;
};
export type RelinkItem = {
  video_id: string;
  group_id: string;
  group_name: string;
  name: string;
  media: string;
  old_path: string;
  missing: boolean;
  new_path?: string | null;
  how?: ("fingerprint" | "pictures") | null;
  problem?: string | null;
  tried?: string[];
  applied?: boolean;
};
export type RelinkReport = {
  items: RelinkItem[];
  searched: string[];
  truncated?: boolean;
  applied?: boolean;
};
export type Observation = {
  video_id: string;
  frame_index: number;
  keypoint_id: string;
  x: number | null;
  y: number | null;
  visibility: "visible" | "occluded" | "absent";
  origin?: "human" | "accepted_prediction" | "accepted_projection" | "imported";
  source_ref?: string | null;
  updated_at?: string | null;
};
export type LabeledFrame = {
  video_id: string;
  frame_index: number;
  status: "in_progress" | "complete" | "skipped" | "flagged";
  complete_policy_hash?: string | null;
  note?: string;
  updated_at?: string | null;
};
export type LabelsResponse = {
  observations: Observation[];
  frames: LabeledFrame[];
};
export type MomentView = {
  video_id: string;
  camera_id: string | null;
  frame_index: number;
  observations: Observation[];
  frame: LabeledFrame | null;
};
export type MomentResponse = {
  group_id: string;
  shared_frame: number;
  views: MomentView[];
};
export type ActionResponse = {
  action_id: string | null;
  action: string | null;
  lines: number;
  changed: {
    [key: string]: any;
  }[];
};
export type ObservationIn = {
  video_id: string;
  frame_index: number;
  keypoint_id: string;
  x?: number | null;
  y?: number | null;
  visibility?: "visible" | "occluded" | "absent";
  origin?: "human" | "accepted_prediction" | "accepted_projection" | "imported";
  source_ref?: string | null;
};
export type PutObservationsRequest = {
  observations: ObservationIn[];
};
export type ObservationKey = {
  video_id: string;
  frame_index: number;
  keypoint_id: string;
};
export type ClearObservationsRequest = {
  keys: ObservationKey[];
};
export type FrameStatusRequest = {
  status: ("in_progress" | "complete" | "skipped" | "flagged") | "auto";
  note?: string | null;
};
export type FrameStatusItem = {
  status: ("in_progress" | "complete" | "skipped" | "flagged") | "auto";
  note?: string | null;
  video_id: string;
  frame_index: number;
};
export type PutFrameStatusesRequest = {
  frames: FrameStatusItem[];
};
export type FrameSummary = {
  video_id: string;
  frame_index: number;
  status: "in_progress" | "complete" | "skipped" | "flagged";
  complete_policy_hash?: string | null;
  note?: string;
  updated_at?: string | null;
  labeled_keypoints: number;
  origins: (
    "human" | "accepted_prediction" | "accepted_projection" | "imported"
  )[];
  stale: boolean;
  reprojection_error_px?: number | null;
  reprojection_suspect?: boolean;
};
export type VideoProgress = {
  video_id: string;
  camera_id: string | null;
  included: boolean;
  labeled_frames?: number;
  complete_frames?: number;
  stale_complete_frames?: number;
  skipped_frames?: number;
  flagged_frames?: number;
  queued_frames?: number;
  observations_by_keypoint?: {
    [key: string]: number;
  };
  observations_by_origin?: {
    [key: string]: number;
  };
};
export type QueueEntry = {
  video_id: string;
  frame_index: number;
  source: string;
  priority?: number;
  updated_at?: string | null;
};
export type QueueUpdate = {
  add?: QueueEntry[];
  remove?: [string, number][];
};
export type SessionSummary = {
  session_id: string;
  author: string | null;
  started_at: string;
  actions: number;
  lines: number;
  first_ts: string | null;
  last_ts: string | null;
  label?: string;
};
export type RevertItem = {
  table: "labels" | "frames" | "boxes" | "queue";
  key: {
    [key: string]: any;
  };
  original: {
    [key: string]: any;
  } | null;
  session_value: {
    [key: string]: any;
  } | null;
  current: {
    [key: string]: any;
  } | null;
  changed_later_by?: string[];
};
export type ActionResult = {
  action_id: string;
  action: string;
  lines: number;
  changed: [
    "labels" | "frames" | "boxes" | "queue",
    {
      [key: string]: any;
    },
  ][];
};
export type RevertReport = {
  session_id: string;
  clean: RevertItem[];
  conflicts: RevertItem[];
  unchanged: number;
  applied?: ActionResult | null;
};
export type RevertRequest = {
  dry_run?: boolean;
  conflicts?: ("skip" | "overwrite") | string[];
};
export type ImportStarted = {
  job: Job;
};
export type FrameCorrection = {
  legacy_video: string;
  video_id: string;
  frame_index: number;
  corrected_index: number;
};
export type UncheckedFrame = {
  legacy_video: string;
  video_id: string;
  frame_index: number;
  reason: string;
};
export type RotatedVideo = {
  legacy_video: string;
  video_id: string;
  quarter_turns: number;
};
export type FrameCheck = {
  status: "checked" | "unavailable" | "off";
  message?: string;
  checked_frames?: number;
  matched_frames?: number;
  corrections?: FrameCorrection[];
  unresolved?: UncheckedFrame[];
  rotated?: RotatedVideo[];
};
export type LegacyImportRequest = {
  csv_path: string;
  tracked_points_path?: string | null;
  group_id: string;
  video_map?: {
    [key: string]: string | null;
  };
  keypoint_map?: {
    [key: string]: string | null;
  };
  on_conflict?: "keep" | "replace";
  check_frames?: boolean;
  frame_check?: FrameCheck | null;
  use_corrections?: boolean;
  dry_run?: boolean;
};
export type LegacyVideoReport = {
  name: string;
  labeled_frames: number;
  points: number;
  video_id: string | null;
  matched_by: "name" | "chosen" | "none";
};
export type LegacyPointReport = {
  name: string;
  points: number;
  in_csv: boolean;
  in_tracked_points: boolean;
  target: string | null;
  matched_by: "name" | "chosen" | "new";
};
export type LegacyImportReport = {
  csv_path: string;
  tracked_points_path: string | null;
  group_id: string;
  videos: LegacyVideoReport[];
  points: LegacyPointReport[];
  keypoints_added?: string[];
  observations?: number;
  frames?: number;
  complete_frames?: number;
  unchanged?: number;
  conflicts?: number;
  on_conflict?: "keep" | "replace";
  out_of_range?: number;
  out_of_image?: number;
  collisions?: number;
  frame_check: FrameCheck;
  warnings?: string[];
  applied?: boolean;
  action_id?: string | null;
};
export type FolderTarget = {
  kind: "video" | "file" | "images" | "skip";
  ref?: string | null;
};
export type DlcImportRequest = {
  dlc_path: string;
  group_id?: string | null;
  group_name?: string | null;
  folder_targets?: {
    [key: string]: FolderTarget;
  };
  unmatched?: "image_set" | "skip";
  search_paths?: string[];
  keypoint_map?: {
    [key: string]: string | null;
  };
  on_conflict?: "keep" | "replace";
  use_corrections?: boolean;
  adopt_model?: boolean;
  checks?: {
    [key: string]: {
      [key: string]: FrameCheck;
    };
  } | null;
  dry_run?: boolean;
};
export type DlcCandidate = {
  target: FolderTarget;
  label: string;
  found_by: "name" | "video_sets" | "dlc_videos" | "search";
  checked?: number;
  matched?: number;
  corrected?: number;
  score?: number;
  problem?: string | null;
};
export type DlcFolderReport = {
  name: string;
  images: number;
  labeled_images: number;
  points: number;
  candidates: DlcCandidate[];
  target: FolderTarget;
  chosen_by: "check" | "user" | "default";
  to_video?: number;
  to_image_set?: number;
  left_out?: number;
};
export type DlcRunReport = {
  iteration: number;
  shuffle: number;
  checkpoints: number;
  best_epochs: number | null;
  run_id?: string | null;
};
export type DlcModelReport = {
  adoptable: boolean;
  reason?: string;
  model_id?: string | null;
  iterations?: number[];
  runs?: DlcRunReport[];
  size_bytes?: number;
  linked_bytes?: number;
  copied_bytes?: number;
  retrainable?: boolean;
};
export type DlcImportReport = {
  dlc_path: string;
  task: string;
  scorer: string;
  engine: string;
  bodyparts: string[];
  folders: DlcFolderReport[];
  points: LegacyPointReport[];
  keypoints_added?: string[];
  edges_added?: string[][];
  group_id?: string | null;
  group_name: string;
  new_group: boolean;
  checks?: {
    [key: string]: {
      [key: string]: FrameCheck;
    };
  };
  observations?: number;
  absent?: number;
  frames?: number;
  unchanged?: number;
  conflicts?: number;
  on_conflict?: "keep" | "replace";
  out_of_image?: number;
  collisions?: number;
  new_video_ids?: string[];
  model: DlcModelReport;
  warnings?: string[];
  applied?: boolean;
  action_ids?: {
    [key: string]: string;
  };
};
export type SnapshotSelection = {
  group_ids?: string[] | null;
  tags_include?: string[];
  tags_exclude?: string[];
  frame_status?: ("complete" | "in_progress")[];
  origins?: (
    "human" | "accepted_prediction" | "accepted_projection" | "imported"
  )[];
  keypoints?: string[] | null;
  max_frames_per_video?: number | null;
  include_absent_as?: "missing" | "skip_frame";
};
export type SplitSpec = {
  strategy?: "random_frame" | "by_video" | "by_group" | "by_tag" | "manual";
  unit?: "frame" | "moment";
  test_fraction?: number;
  val_fraction?: number;
  seed?: number;
  stratify_by?: "none" | "group" | "tag";
  manual?: {
    [key: string]: "train" | "val" | "test";
  };
};
export type SplitCount = {
  items?: number;
  moments?: number;
  visible_by_keypoint?: {
    [key: string]: number;
  };
};
export type SnapshotStats = {
  items: number;
  by_split: {
    [key: string]: SplitCount;
  };
  by_split_and_group: {
    [key: string]: {
      [key: string]: number;
    };
  };
  by_video: {
    [key: string]: number;
  };
};
export type CheckResult = {
  check: string;
  level: "error" | "warn" | "info";
  message: string;
  count?: number;
  examples?: string[];
};
export type SnapshotSummary = {
  snapshot_id: string;
  name: string;
  created_at: string;
  selection: SnapshotSelection;
  split: SplitSpec;
  keypoint_ids: string[];
  stats: SnapshotStats;
  checks: CheckResult[];
  parent_snapshot_id: string | null;
  exports?: string[];
};
export type CreateSnapshotRequest = {
  name?: string;
  selection?: SnapshotSelection;
  split?: SplitSpec;
  parent_snapshot_id?: string | null;
  dry_run?: boolean;
};
export type SnapshotDetail = {
  snapshot_id: string;
  name: string;
  created_at: string;
  selection: SnapshotSelection;
  split: SplitSpec;
  keypoint_ids: string[];
  stats: SnapshotStats;
  checks: CheckResult[];
  parent_snapshot_id: string | null;
  exports?: string[];
  stale_items: number;
};
export type ExportStarted = {
  job: Job;
};
export type ExportOptions = {
  scorer?: string;
  task?: string | null;
};
export type StartExportRequest = {
  backend?: "dlc";
  options?: ExportOptions;
};
export type ManifestKeypoint = {
  keypoint_id: string;
  name: string;
  column: number;
};
export type ExportItem = {
  video_id: string;
  frame_index: number;
  split: "train" | "val" | "test";
  path: string;
  sha256: string;
  content_hash: number;
};
export type ExportManifest = {
  snapshot_id: string;
  backend: string;
  adapter_version: string;
  framework_target: string;
  options: {
    [key: string]: any;
  };
  conversion: string;
  keypoints: ManifestKeypoint[];
  items: ExportItem[];
  decoder: {
    [key: string]: string;
  };
  created_at?: string;
  notes?: string[];
};
export type ExportSummary = {
  backend: string;
  path: string;
  manifest: ExportManifest;
  checks: CheckResult[];
};
export type ReviewPoint = {
  name: string;
  x: number | null;
  y: number | null;
  visible: boolean;
};
export type ReviewItem = {
  image_path: string;
  split: ("train" | "val" | "test") | null;
  points: ReviewPoint[];
  source?: string | null;
};
export type ReviewPage = {
  total: number;
  items: ReviewItem[];
};
export type EnvStatus = {
  name: string;
  display_name: string;
  framework: string;
  supported_versions: string;
  testing: boolean;
  state: "missing" | "installing" | "ready" | "outdated" | "broken";
  kind?: ("managed" | "external") | null;
  python?: string | null;
  env_dir?: string | null;
  framework_version?: string | null;
  device?: {
    [key: string]: any;
  };
  checked_at?: string | null;
  error?: string | null;
  install_job_id?: string | null;
  problems?: string[];
};
export type EnvJobStarted = {
  job: Job;
  status: EnvStatus;
};
export type InstallEnvRequest = {
  repair?: boolean;
};
export type UseExistingEnvRequest = {
  python: string;
};
export type ModelRun = {
  run_id: string;
  name: string;
  state:
    | "queued"
    | "preparing"
    | "training"
    | "evaluating"
    | "succeeded"
    | "failed"
    | "cancelled";
  iteration: number | null;
  shuffle: number | null;
  snapshot_id: string;
  created_at: string;
  net_type?: string | null;
  epochs?: number | null;
  test_rmse_px?: number | null;
  train_rmse_px?: number | null;
};
export type ModelInfo = {
  model_id: string;
  name: string;
  backend: string;
  path: string;
  keypoints: string[];
  edges: string[][];
  created_at: string;
  last_used_at: string | null;
  iterations: {
    [key: string]: any;
  }[];
  runs: ModelRun[];
};
export type CreateModelRequest = {
  name: string;
  backend?: string;
  keypoint_ids?: string[] | null;
};
export type RenameModelRequest = {
  name: string;
};
export type SessionInfo = {
  run_id: string;
  model_id: string | null;
  checkpoint: string;
  state: "starting" | "ready" | "failed" | "closed";
  message?: string;
  device?: string | null;
  error?: string | null;
  started_at: string;
  served_frames?: number;
};
export type StartSessionRequest = {
  run_id: string;
};
export type PredictedPoint = {
  keypoint_id: string;
  x: number;
  y: number;
  confidence: number;
};
export type FramePrediction = {
  video_id: string;
  frame_index: number;
  points: PredictedPoint[];
};
export type FrameRef = {
  video_id: string;
  frame_index: number;
};
export type PredictionsResponse = {
  items: FramePrediction[];
  missing: FrameRef[];
  superseded?: boolean;
  error?: string | null;
};
export type PredictionsQuery = {
  run_id: string;
  items: FrameRef[];
  predict?: boolean;
  priority?: "visible" | "lookahead";
  client?: string;
};
export type BackgroundRequest = {
  run_id: string;
  video_ids: string[];
  stride?: number;
  pace?: "low" | "medium" | "full";
};
export type PredictionSummary = {
  frame_count: number;
  frames: number[];
  confident: number[];
};
export type VideoCoverage = {
  video_id: string;
  group_id: string;
  camera: string;
  frame_count: number;
  predicted: number;
};
export type ExportStarted2 = {
  job: Job;
  path: string;
};
export type ExportPredictionsRequest = {
  run_id: string;
  video_ids: string[];
  format?: "csv_long" | "csv_wide" | "dlc_csv" | "dlc_h5" | "parquet";
};
export type SuggestReason = {
  signal: "low_confidence" | "jump" | "disagreement";
  score: number;
  keypoint_id?: string | null;
  value?: number | null;
  ratio?: number | null;
  count?: number | null;
  total?: number | null;
  gap?: number | null;
};
export type FrameSuggestion = {
  video_id: string;
  frame_index: number;
  priority: number;
  reasons: SuggestReason[];
};
export type SuggestResponse = {
  suggestions: FrameSuggestion[];
  predicted: {
    [key: string]: number;
  };
  frame_counts: {
    [key: string]: number;
  };
  candidates: {
    [key: string]: number;
  };
};
export type SuggestRequest = {
  run_id: string;
  group_id: string;
  signals?: ("low_confidence" | "jump" | "disagreement")[];
  min_confidence?: number;
  jump_factor?: number;
  jump_min_px?: number;
  compare_run_id?: string | null;
  disagreement_px?: number;
  max_count?: number;
  spacing?: number;
};
export type AcceptResponse = {
  action_id: string | null;
  action: string | null;
  lines: number;
  changed: {
    [key: string]: any;
  }[];
  accepted?: number;
  skipped_existing?: number;
  below_threshold?: number;
  outside_image?: number;
};
export type AcceptItem = {
  video_id: string;
  frame_index: number;
  keypoint_ids?: string[] | null;
  x?: number | null;
  y?: number | null;
};
export type AcceptRequest = {
  run_id: string;
  group_id: string;
  items: AcceptItem[];
  min_confidence?: number;
  overwrite?: boolean;
};
export type TrainingConfigInfo = {
  backend: string;
  display_name: string;
  json_schema: {
    [key: string]: any;
  };
  defaults: {
    [key: string]: any;
  };
};
export type HealthWarning = {
  code: string;
  severity: "info" | "warn" | "error";
  message: string;
  suggestion?: string;
  step?: number | null;
  at?: string;
};
export type StartRunRequest = {
  snapshot_id: string;
  backend?: string;
  name?: string;
  config?: {
    [key: string]: any;
  };
  confirm_warnings?: boolean;
  model_id?: string | null;
};
export type Checkpoint = {
  path: string;
  epochs?: number | null;
  best?: boolean;
};
export type KeypointError = {
  name: string;
  count: number;
  rmse_px: number | null;
  median_px: number | null;
};
export type SplitEvaluation = {
  images: number;
  points: number;
  rmse_px: number | null;
  median_px: number | null;
  pck: {
    [key: string]: number | null;
  };
  keypoints: KeypointError[];
};
export type Evaluation = {
  checkpoint: string;
  splits: {
    [key: string]: SplitEvaluation;
  };
  missing_predictions?: number;
  computed_at?: string;
};
export type RunError = {
  code: string;
  message: string;
  log_tail?: string[];
};
export type RunRecord = {
  run_id: string;
  name: string;
  snapshot_id: string;
  backend: string;
  config: {
    [key: string]: any;
  };
  state?:
    | "queued"
    | "preparing"
    | "training"
    | "evaluating"
    | "succeeded"
    | "failed"
    | "cancelled";
  job_id?: string | null;
  created_at?: string;
  started_at?: string | null;
  finished_at?: string | null;
  progress?: number | null;
  message?: string;
  device?: string | null;
  model_id?: string | null;
  model_path?: string | null;
  iteration?: number | null;
  shuffle?: number | null;
  environment?: {
    [key: string]: any;
  };
  app_version?: string;
  checkpoints?: Checkpoint[];
  latest?: {
    [key: string]: number | null;
  };
  evaluation?: Evaluation | null;
  warnings?: HealthWarning[];
  error?: RunError | null;
};
export type RunStarted = {
  run: RunRecord;
  job: Job;
  warnings: HealthWarning[];
};
export type MetricPoint = {
  seq: number;
  step: number | null;
  name: string;
  split: "train" | "val" | "test";
  value: number | null;
  nan?: boolean;
  raw_name: string;
  ts: number;
};
export type FsEntry = {
  name: string;
  path: string;
  is_dir: boolean;
  is_project?: boolean;
  size?: number | null;
  modified?: number | null;
};
export type FsPlace = {
  name: string;
  path: string;
};
export type FsListing = {
  path: string;
  requested: string;
  exists: boolean;
  parent: string | null;
  is_project: boolean;
  entries: FsEntry[];
  truncated: boolean;
  places: FsPlace[];
};
export type DebugReport = {
  generated_at: string;
  app?: {
    [key: string]: any;
  };
  settings?: {
    [key: string]: any;
  };
  project?: {
    [key: string]: any;
  } | null;
  jobs?: {
    [key: string]: any;
  }[];
  runs?: {
    [key: string]: any;
  }[];
  models?: {
    [key: string]: any;
  }[];
  environments?: {
    [key: string]: any;
  }[];
  inference_sessions?: {
    [key: string]: any;
  }[];
  logs?: string[];
  errors?: string[];
};
export type Health = {
  ok?: boolean;
  version: string;
  project: string | null;
  log_session: string;
};
export const {
  useRecentProjectsQuery,
  useCreateProjectMutation,
  useOpenProjectMutation,
  useCloseProjectMutation,
  useGetProjectQuery,
  usePatchProjectMutation,
  useGetSkeletonQuery,
  usePutSkeletonMutation,
  useGetUserSettingsQuery,
  usePutUserSettingsMutation,
  useGetAuthorSuggestionQuery,
  useGetUserStateQuery,
  usePatchUserStateMutation,
  useGetSessionQuery,
  usePatchSessionMutation,
  useListGroupsQuery,
  useCreateGroupMutation,
  useGetGroupQuery,
  usePatchGroupMutation,
  useDeleteGroupMutation,
  useAddVideosMutation,
  useRemoveVideoMutation,
  useGetCalibrationQuery,
  useImportCalibrationMutation,
  useDeleteCalibrationMutation,
  useSetCalibrationAssignmentMutation,
  useTestCalibrationAssignmentMutation,
  useGetMomentGeometryQuery,
  useAcceptProjectionsMutation,
  useGetReprojectionQaQuery,
  useGetVideoQuery,
  usePatchVideoMutation,
  useGetIndexQuery,
  useRelinkVideosMutation,
  useRelinkReportQuery,
  useGetLabelsQuery,
  useGetMomentQuery,
  usePutObservationsMutation,
  useClearObservationsMutation,
  usePutFrameStatusMutation,
  usePutFrameStatusesMutation,
  useListFramesQuery,
  useGetProgressQuery,
  useGetQueueQuery,
  useUpdateQueueMutation,
  useUndoMutation,
  useRedoMutation,
  useGroupSessionsQuery,
  useRevertSessionMutation,
  useImportLegacyCsvMutation,
  useImportReportQuery,
  useImportDlcProjectMutation,
  useDlcImportReportQuery,
  useListDatasetsQuery,
  useCreateDatasetMutation,
  useGetDatasetQuery,
  useExportDatasetMutation,
  useGetDatasetExportQuery,
  useReviewDatasetExportQuery,
  useDatasetExportFileQuery,
  useListBackendsQuery,
  useGetBackendEnvQuery,
  useInstallBackendEnvMutation,
  useUseExistingBackendEnvMutation,
  useCheckBackendEnvMutation,
  useRemoveBackendEnvMutation,
  useListModelsQuery,
  useCreateModelMutation,
  useGetModelQuery,
  useRenameModelMutation,
  useListInferenceSessionsQuery,
  useStartInferenceSessionMutation,
  useStopInferenceSessionMutation,
  useQueryPredictionsMutation,
  useStartBackgroundPredictionMutation,
  usePredictionSummaryQuery,
  usePredictionCoverageQuery,
  useExportRunPredictionsMutation,
  useSuggestFramesMutation,
  usePredictedFramesQuery,
  useAcceptPredictionsMutation,
  useGetTrainingConfigQuery,
  usePreflightRunMutation,
  useListRunsQuery,
  useStartRunMutation,
  useGetRunQuery,
  useGetRunMetricsQuery,
  useGetRunLogQuery,
  useCancelRunMutation,
  useListJobsQuery,
  useGetJobQuery,
  useCancelJobMutation,
  useJobLogQuery,
  useBrowseQuery,
  useGetDebugReportQuery,
  useHealthQuery,
} = injectedRtkApi;
