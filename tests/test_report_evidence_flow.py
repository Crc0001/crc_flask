import base64
from datetime import date
from io import BytesIO
import json
from types import SimpleNamespace

import pytest


def test_uploaded_evidence_can_be_opened_from_saved_report(
    app, client, temp_operator, restore_permissions, tiny_image, monkeypatch,
):
    if app.config['APP_ROLE'] != 'vendor':
        pytest.skip('The three detection inputs run in vendor mode.')

    from PIL import Image

    from app.extensions import db
    from app.models.maldi_reference import MaldiReference
    from app.models.sample import Sample, SampleReportEvidence
    from app.models.strain import Strain
    from app.models.user import ROLE_OPERATOR, default_role_permissions, set_role_permissions
    from app.routes import ai_detection, maldi_matching
    from conftest import login

    code = 'QA-ARCHIVE-FLOW'
    known_name = 'QA catalog entry'
    toy_sequence = 'ACGT' * 15
    original_tof = b'# Simulated QA fixture\r\nCOM=QA-TOF\r\n1000 40\r\n1200 20\r\n'
    chart_buffer = BytesIO()
    Image.new('RGB', (8, 8), 'white').save(chart_buffer, format='PNG')
    chart = chart_buffer.getvalue()
    with app.app_context():
        set_role_permissions(ROLE_OPERATOR, default_role_permissions(include_maldi=True))
        strain = Strain(name=known_name, strain_code='QA-ARCHIVE-KB', summary='QA catalog detail')
        reference = MaldiReference(strain=strain, sample_id='QA-REF', peaks=[[1000, 1], [1200, 0.5]])
        db.session.add(reference)
        db.session.commit()
        strain_id, reference_id = strain.id, reference.id

    def classify(image_bytes, _filename, _upload_dir, _result_dir, **_kwargs):
        assert image_bytes == tiny_image
        top = {'matched_strain_name': 'QA image match', 'match_score': 0.75}
        return {'ok': True, 'top_candidates': [top], 'top_detection': top,
                'input_risk': {}, 'plate_crop': {}, 'image_selection': {'applied': False},
                'low_confidence': False, 'result_filename': 'qa.jpg', 'result_path': 'qa.jpg', 'message': 'QA'}

    def match_tof(query_peaks, **_kwargs):
        assert query_peaks == [[1000.0, 40.0], [1200.0, 20.0]]
        return [{'reference_id': reference_id, 'strain_name': 'QA TOF match', 'score': 0.8,
                 'cosine_sim': 0.75, 'query_coverage': 0.5, 'ref_coverage': 0.5, 'matched_count': 2}]

    def match_sequence(_junk, query, _reference):
        assert query == toy_sequence
        return SimpleNamespace(ratio=lambda: 0.9, find_longest_match=lambda *_: SimpleNamespace(size=54))

    monkeypatch.setattr(ai_detection, 'run_recognition', classify)
    monkeypatch.setattr(maldi_matching, 'match_query_against_references', match_tof)
    monkeypatch.setattr(maldi_matching, 'generate_comparison_plot', lambda **_: base64.b64encode(chart).decode('ascii'))
    monkeypatch.setattr(maldi_matching, '_get_16s_references', lambda: [{
        'reference_id': 1, 'strain_id': strain_id, 'strain_name': 'QA sequence match',
        'scientific_name': 'QA simulated source', 'sequence': toy_sequence,
    }])
    monkeypatch.setattr(maldi_matching, 'SequenceMatcher', match_sequence)

    try:
        assert login(client, temp_operator.username, 'TestPass123').status_code == 302
        knowledge = client.get('/strain_showcase/', query_string={'q': 'QA-ARCHIVE-KB', 'environment_only': '1'})
        assert knowledge.status_code == 200 and known_name in knowledge.get_data(as_text=True)
        detail = client.get(f'/strain_showcase/environment/{strain_id}')
        assert detail.status_code == 200 and 'QA catalog detail' in detail.get_data(as_text=True)

        detection_page = client.get('/ai_detection').get_data(as_text=True)
        assert 'data-max-bytes="2097152"' in detection_page
        assert '2 MB' in detection_page
        image_result = client.post('/api/orb_detect', data={
            'image': (BytesIO(tiny_image), 'original.jpg'),
        }).get_json()
        assert image_result['success'] and image_result['recommended_strain_name'] == 'QA image match'
        tof_result = client.post('/api/maldi/match', data={
            'file': (BytesIO(original_tof), 'input-spectrum.txt'),
        }).get_json()
        assert tof_result['success'] and tof_result['query_info']['peak_count'] == 2
        sequence_result = client.post('/api/16s/match', data={
            'sequence': '>QA demo header\r\n' + toy_sequence[:30].lower() + '\r\n' + toy_sequence[30:],
        }).get_json()
        assert sequence_result['success'] and sequence_result['query_info']['length'] == len(toy_sequence)

        date_filter = {name: date.today().isoformat() for name in ('start_date', 'end_date')}
        before = client.get('/analysis/dashboard', query_string=date_filter).get_json()['summary']['total']
        report = {
            'sample_code': code, 'source_location': 'QA lab',
            'strain_name': image_result['recommended_strain_name'], 'detection_result': 'QA reviewed conclusion',
            'image': (BytesIO(tiny_image), 'original.jpg'),
            'maldi_image': (BytesIO(base64.b64decode(tof_result['comparison_plot'])), 'chart.png'),
            'maldi_txt': (BytesIO(original_tof), 'input-spectrum.txt'),
            'maldi_candidates': json.dumps(tof_result['candidates']),
            'sequence_16s': sequence_result['query_info']['sequence'],
            'result_16s': json.dumps(sequence_result['candidates']),
        }
        saved = client.post('/api/save_detection_report', data=report)
        assert saved.status_code == 200 and saved.get_json()['action'] == 'created'
        sample_id, href = (saved.get_json()[key] for key in ('sample_id', 'evidence_url'))

        listing = client.get('/strain_db/', query_string={'keyword': code}).get_data(as_text=True)
        assert code in listing and f'href="{href}"' in listing
        archived = client.get(href).get_data(as_text=True)
        for expected in ('original.jpg', 'input-spectrum.txt', 'QA TOF match', '80.00%', 'QA sequence match',
                         '90.00%', toy_sequence, '60 bp', 'QA reviewed conclusion'):
            assert expected in archived
        assert 'QA demo header' not in archived
        original = client.get(href + '/image')
        assert original.data == tiny_image and original.mimetype == 'image/jpeg'
        download = client.get(href + '/tof')
        assert download.data == original_tof and 'attachment; filename=input-spectrum.txt' in download.headers['Content-Disposition']
        assert client.get(f'/strain_db/mass_spectrum/{sample_id}').data == chart
        assert app.test_client().get(href + '/tof').status_code == 302
        trend = client.get('/analysis/dashboard', query_string=date_filter).get_json()
        assert trend['summary']['total'] == before + 1
        assert any(item['label'] == 'QA image match' for item in trend['strains'])

        assert client.post(f'/strain_db/delete/{sample_id}').get_json()['success']
        assert client.get(href + '/image').status_code == 404
        assert client.get('/analysis/dashboard', query_string=date_filter).get_json()['summary']['total'] == before
    finally:
        with app.app_context():
            sample = Sample.query.filter_by(sample_code=code).first()
            if sample:
                evidence = db.session.get(SampleReportEvidence, sample.id)
                if evidence:
                    db.session.delete(evidence)
                db.session.delete(sample)
            db.session.delete(db.session.get(MaldiReference, reference_id))
            db.session.delete(db.session.get(Strain, strain_id))
            db.session.commit()
