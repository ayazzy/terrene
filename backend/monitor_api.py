"""Terrene Monitor HTTP API for councils. Included by backend.api."""
import json

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from backend import monitor
from backend.api import organization

router = APIRouter(prefix='/api/monitor')


class FileInput(BaseModel):
    filename: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=2, max_length=20_000_000)


class VisitInput(BaseModel):
    visited: str
    outcome: str
    notes: str = Field(default='', max_length=5000)
    recorded_by: str | None = Field(default=None, max_length=200)
    run_id: str | None = None


class ContactInput(BaseModel):
    email: str = Field(max_length=254)


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except monitor.MonitorError as exc:
        raise HTTPException(404 if str(exc) == 'not_found' else 422, 'Record not found' if str(exc) == 'not_found' else str(exc))
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@router.get('/councils')
def councils(org=Depends(organization)):
    return monitor.councils(org)


@router.post('/register')
def import_register(data: FileInput, org=Depends(organization)):
    return _call(monitor.import_register, org, data.content.encode(), data.filename)


@router.post('/boundaries')
def upload_boundaries(data: FileInput, org=Depends(organization)):
    return _call(monitor.upload_boundaries, org, data.content.encode(), data.filename)


@router.get('/overview')
def overview(lpa: str, org=Depends(organization)):
    return monitor.overview(org, lpa)


@router.get('/sites/{reference}')
def site(reference: str, org=Depends(organization)):
    return _call(monitor.site_detail, org, reference)


@router.post('/sites/{reference}/visits')
def visit(reference: str, data: VisitInput, org=Depends(organization)):
    return _call(monitor.record_visit, org, reference, **data.model_dump())


@router.get('/images/{sha}.png')
def image(sha: str, org=Depends(organization)):
    return Response(_call(monitor.image, org, sha), media_type='image/png',
                    headers={'Cache-Control': 'private, max-age=31536000, immutable'})


@router.get('/runs')
def runs(lpa: str, org=Depends(organization)):
    return [{k: r[k] for k in ('id', 'lpa', 'module_version', 'created')} | {'counts': r['summary']['counts']}
            for r in monitor.runs(org, lpa)]


@router.get('/export.csv')
def export_csv(lpa: str, org=Depends(organization)):
    return Response(monitor.export_csv(org, lpa), media_type='text/csv',
                    headers={'Content-Disposition': 'attachment; filename="gain-sites.csv"'})


@router.get('/export.geojson')
def export_geojson(lpa: str, org=Depends(organization)):
    return Response(json.dumps(monitor.export_geojson(org, lpa)), media_type='application/geo+json',
                    headers={'Content-Disposition': 'attachment; filename="gain-sites.geojson"'})


@router.get('/report', response_class=HTMLResponse)
def report(lpa: str, org=Depends(organization)):
    return HTMLResponse(_call(monitor.report_html, org, lpa))


@router.get('/alerts')
def alerts(org=Depends(organization)):
    return {'contacts': monitor.contacts(org), 'alerts': monitor.alerts(org)}


@router.post('/alerts/contacts')
def add_contact(data: ContactInput, org=Depends(organization)):
    return _call(monitor.add_contact, org, data.email)


@router.post('/alerts/contacts/{contact_id}/remove')
def remove_contact(contact_id: str, org=Depends(organization)):
    monitor.remove_contact(org, contact_id)
    return {'removed': contact_id}
