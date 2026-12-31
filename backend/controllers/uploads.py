from contextlib import contextmanager
from typing import Annotated
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from starlette.requests import ClientDisconnect

from backend.business_logic import uploads
from backend.controllers.schemas import (
    AssetTier, CheckUploadHashes, CommittedUpload, CommitUploadedFile, CompleteMultipartUpload,
    DirectUploadReservation, LocalUploadReservation, MultipartUploadReservation,
    ResolvedUploadAsset, UploadHashMatch, UploadRequest,
)


router = APIRouter()
_NO_STORE = {"Cache-Control": "no-store"}


@contextmanager
def _upload_errors():
    try:
        yield
    except uploads.UploadNotFound as error:
        raise HTTPException(404, str(error)) from error
    except uploads.UploadExpired as error:
        raise HTTPException(410, str(error)) from error
    except uploads.UploadConflict as error:
        raise HTTPException(409, str(error)) from error
    except uploads.InvalidUpload as error:
        raise HTTPException(422, str(error)) from error
    except uploads.UploadTooLarge as error:
        raise HTTPException(413, str(error)) from error
    except uploads.UploadUnavailable as error:
        raise HTTPException(503, str(error)) from error
    except ClientDisconnect as error:
        raise HTTPException(400, "Upload interrupted") from error
    except (BotoCoreError, ClientError, OSError) as error:
        raise HTTPException(502, "Could not access upload storage") from error


def _run_upload(operation, *args, **kwargs):
    with _upload_errors():
        return operation(*args, **kwargs)


@router.post("/capture-batches/check-hashes", response_model=list[UploadHashMatch], response_model_exclude_unset=True)
def check_hashes(payload: CheckUploadHashes):
    return _run_upload(uploads.check_hashes, payload.hashes)


@router.get("/v2/upload", response_model=DirectUploadReservation | LocalUploadReservation)
def reserve_single_upload(request: Annotated[UploadRequest, Query()], response: Response):
    response.headers.update(_NO_STORE)
    return _run_upload(uploads.reserve_upload, request.filename, request.mime_type, request.size_bytes, request.sha256)


@router.get("/v2/upload/multipart", response_model=MultipartUploadReservation | LocalUploadReservation)
def reserve_multipart_upload(request: Annotated[UploadRequest, Query()], response: Response):
    response.headers.update(_NO_STORE)
    return _run_upload(
        uploads.reserve_upload, request.filename, request.mime_type, request.size_bytes, request.sha256, multipart=True,
    )


@router.post("/v2/upload/multipart/complete", status_code=204)
def complete_multipart_upload(payload: CompleteMultipartUpload):
    parts = [{"PartNumber": part.partNumber, "ETag": part.etag} for part in payload.parts]
    _run_upload(uploads.complete_multipart, payload.reservationId, parts)


@router.put("/v2/uploads/{reservation_id}/content", status_code=204)
async def upload_local_content(reservation_id: UUID, request: Request):
    with _upload_errors():
        await uploads.receive_local_upload(reservation_id, request.stream())


@router.post("/v2/files", response_model=CommittedUpload, status_code=201)
def commit_file(payload: CommitUploadedFile):
    return _run_upload(uploads.commit_file, payload.reservationId, payload.width, payload.height)


@router.get("/v2/assets/{asset_id}/url", response_model=ResolvedUploadAsset)
def resolve_asset_url(asset_id: UUID, response: Response, tier: AssetTier = "original"):
    response.headers.update(_NO_STORE)
    return _run_upload(uploads.resolve_asset, asset_id, tier)


@router.get("/v2/assets/{asset_id}/content", response_class=FileResponse)
def stream_local_asset(asset_id: UUID, tier: AssetTier = "original"):
    path, mime_type = _run_upload(uploads.local_asset, asset_id, tier)
    return FileResponse(path, media_type=mime_type, headers={**_NO_STORE, "X-Content-Type-Options": "nosniff"})
