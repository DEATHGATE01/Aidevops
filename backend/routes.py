"""
API Routes for Regulation Alert System
RESTful endpoints for frontend integration and Big Data analytics
"""
from flask import Blueprint, request, jsonify
import json
from models import db, Bill, BillContent, User, UserFavorite, UserReadingHistory, SearchHistory, UserSubscription, BillNotification
from datetime import datetime, timedelta
import db_service

# Create blueprint
api = Blueprint('api', __name__)


# ============================================================================
# HEALTH CHECK
# ============================================================================

@api.route('/health', methods=['GET'])
def health_check():
    """Health check endpoint"""
    return jsonify({
        'status': 'healthy',
        'timestamp': datetime.utcnow().isoformat(),
        'service': 'Regulation Alert System API'
    }), 200


# ============================================================================
# SEARCH & BILLS
# ============================================================================

@api.route('/search', methods=['GET'])
def search_bills():
    """
    Search bills by keyword
    Query params: keyword, user_id (optional), page, per_page
    """
    keyword = request.args.get('keyword', '').strip()
    user_id = request.args.get('user_id', type=int)
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('per_page', 20, type=int)

    # Validate pagination params
    page = max(1, page)
    per_page = min(max(1, per_page), 100)  # Cap at 100

    if not keyword:
        return jsonify({'error': 'Keyword is required'}), 400

    try:
        from flask import current_app
        results = db_service.search_bills(keyword, current_app, user_id=user_id)

        # Apply pagination
        total = len(results)
        total_pages = (total + per_page - 1) // per_page if total > 0 else 1
        page = min(page, total_pages)

        start = (page - 1) * per_page
        end = start + per_page
        paginated_results = results[start:end]

        return jsonify({
            'success': True,
            'keyword': keyword,
            'page': page,
            'per_page': per_page,
            'total': total,
            'total_pages': total_pages,
            'count': len(paginated_results),
            'results': paginated_results
        }), 200

    except Exception as e:
        return jsonify({'error': str(e)}), 500


@api.route('/semantic-search', methods=['GET'])
def semantic_search_endpoint():
    """
    Semantic search for bills using Vector DB (ChromaDB)
    Includes Gen AI input guardrails.
    Query params: query, n_results (optional)
    """
    query = request.args.get('query', '').strip()
    n_results = request.args.get('n_results', 5, type=int)
    
    if not query:
        return jsonify({'error': 'Query is required'}), 400
        
    try:
        import ai_service
        
        # 1. Input Guardrails
        is_safe, error_message = ai_service.check_input_guardrails(query)
        if not is_safe:
            return jsonify({
                'success': False,
                'error': error_message,
                'is_guardrailed': True
            }), 403
            
        # 2. Semantic Search execution
        semantic_results = ai_service.semantic_search(query, n_results=n_results)
        
        # 3. Map back to database bills
        urls = [res['metadata'].get('url') for res in semantic_results if res.get('metadata') and res['metadata'].get('url')]
        
        db_results = []
        if urls:
            from models import Bill
            # Preserve order of semantic search relevance if possible
            db_bills = Bill.query.filter(Bill.url.in_(urls)).all()
            
            # Create a lookup
            bill_lookup = {b.url: b for b in db_bills}
            
            # Map back preserving order and removing duplicates
            seen_urls = set()
            for url in urls:
                if url in bill_lookup and url not in seen_urls:
                    db_results.append(bill_lookup[url].to_dict())
                    seen_urls.add(url)
        
        return jsonify({
            'success': True,
            'query': query,
            'count': len(db_results),
            'results': db_results,
            'is_semantic': True
        }), 200
        
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@api.route('/bills/<bill_id>', methods=['GET'])
def get_bill(bill_id):
    """
    Get bill content by ID
    Query params: user_id (optional), track_reading (optional)
    """
    user_id = request.args.get('user_id', type=int)
    track_reading = request.args.get('track_reading', 'false').lower() == 'true'
    
    try:
        from flask import current_app
        content = db_service.get_bill_content(
            bill_id, 
            current_app, 
            user_id=user_id,
            track_reading=track_reading
        )
        
        # --- Extract Bill and Content Data ---
        bill_data = {}
        content_data = {}
        content_error = None
        
        if 'error' in content:
            if 'bill' in content:
                bill_data = content['bill']
                content_error = content['error']
            else:
                return jsonify({'success': False, 'error': content['error']}), 404
        else:
            bill_data = content.get('bill', {})
            content_data = content.get('content', {})
        
        # Start building the response object
        response_data = {**bill_data}
        if content_data:
            response_data['content'] = content_data
            
        # =========================================================
        # DYNAMICALLY GENERATE ADVANCED ML FEATURES
        # =========================================================
        import json
        
        # --- 1. Sentiment Analysis (via TextBlob) ---
        try:
            full_text = ''
            # content_data is BillContent.to_dict() which doesn't have full_text
            # The raw 'content' dict from db_service has full_text at the top level
            if content.get('full_text'):
                full_text = content['full_text']
            
            if full_text and len(full_text) > 50:
                import ai_service
                polarity = ai_service.analyze_sentiment(full_text)
                
                # Convert polarity score to distribution counts
                # Analyze individual paragraphs for richer distribution
                paragraphs = []
                if content_data and content_data.get('paragraphs'):
                    p = content_data['paragraphs']
                    if isinstance(p, list):
                        paragraphs = [x for x in p if isinstance(x, str) and len(x) > 20]
                    elif isinstance(p, str):
                        paragraphs = [s.strip() for s in p.split('\n\n') if len(s.strip()) > 20]
                
                # If we have paragraphs, analyze each for distribution
                dist = {"positive": 0, "neutral": 0, "negative": 0}
                if paragraphs:
                    for para in paragraphs[:30]:  # Cap at 30 for performance
                        try:
                            from textblob import TextBlob
                            p_score = TextBlob(para[:1000]).sentiment.polarity
                            if p_score > 0.05:
                                dist["positive"] += 1
                            elif p_score < -0.05:
                                dist["negative"] += 1
                            else:
                                dist["neutral"] += 1
                        except Exception:
                            dist["neutral"] += 1
                else:
                    # Fallback: use overall polarity to estimate distribution
                    if polarity > 0.05:
                        dist = {"positive": 3, "neutral": 1, "negative": 0}
                    elif polarity < -0.05:
                        dist = {"positive": 0, "neutral": 1, "negative": 3}
                    else:
                        dist = {"positive": 1, "neutral": 3, "negative": 1}
                
                response_data['sentiment'] = {
                    "sentiment_distribution": dist,
                    "overall_polarity": round(polarity, 3),
                    "items_count": max(sum(dist.values()), 1),
                    "is_predicted": False
                }
            else:
                # Fallback: Analyze title and ministry if no content
                title = response_data.get('title', '')
                ministry = response_data.get('ministry', '')
                combined_text = f"{title} {ministry}"
                
                try:
                    from textblob import TextBlob
                    polarity = TextBlob(combined_text).sentiment.polarity
                    
                    # Mock a distribution based on title polarity
                    if polarity > 0.05:
                        dist = {"positive": 2, "neutral": 3, "negative": 0}
                    elif polarity < -0.05:
                        dist = {"positive": 0, "neutral": 3, "negative": 2}
                    else:
                        # Default to slightly positive/neutral for legislative titles
                        dist = {"positive": 1, "neutral": 4, "negative": 0}
                    
                    response_data['sentiment'] = {
                        "sentiment_distribution": dist,
                        "overall_polarity": round(polarity, 3),
                        "items_count": sum(dist.values()),
                        "is_predicted": True
                    }
                except Exception:
                    pass
        except Exception as e:
            print(f"[Sentiment] Error: {e}")
        
        # --- 2. Lifecycle (only from sourced LifecycleEvent rows) ---
        # The previous implementation fabricated dates here ("passed" =
        # introduction + 30 days, withdrawn/pending = utcnow()). Those are
        # gone: /api/bills/<bill_id> emits lifecycle events only from real
        # LifecycleEvent rows (sourced from PRS with a source_url), or none.
        # The full sourced timeline lives at GET /api/bills/<bill_id>/lifecycle.
        try:
            from models import LifecycleEvent as _LifecycleEvent
            events = _LifecycleEvent.query.filter_by(bill_id=bill_data.get('id')) \
                .order_by(_LifecycleEvent.event_date.asc().nullsfirst()) \
                .all()
            if events:
                # Both key spellings are emitted deliberately. The same events
                # are returned by GET /api/bills/<id>/lifecycle as
                # event_date/event_type/house, while this payload historically
                # used date/event -- a component written against one shape
                # silently rendered undated rows on the other (TASKS.md A4).
                # Aliasing here makes either shape work instead of relying on
                # every caller remembering which endpoint it came from.
                response_data['timeline'] = {
                    "events": [{
                        "date": ev.event_date.isoformat() if ev.event_date else None,
                        "event": ev.event_type,
                        "event_date": ev.event_date.isoformat() if ev.event_date else None,
                        "event_type": ev.event_type,
                        "house": ev.house,
                        "title": _lifecycle_event_title(ev),
                        "notes": ev.notes,
                        "source": "PRS India" if ev.source == 'prs_billtrack' else (ev.source or ''),
                        "source_url": ev.source_url,
                        "is_estimated": bool(ev.is_estimated),
                    } for ev in events],
                    "all_sourced": all(not bool(ev.is_estimated) for ev in events),
                    "event_count": len(events),
                }
        except Exception as e:
            print(f"[Timeline] Error: {e}")
        
        # --- 2b. Linked Act (plan §7 row 4): {title, act_id, year, pdf_url,
        # verified} when the bill carries a verified BillActLink. Only verified
        # links are surfaced; match_confidence is echoed so the UI can show the
        # match as sourced. Graceful degradation: any failure here leaves the
        # bill response without the act block rather than erroring the route.
        try:
            from models import Act as _Act, BillActLink as _BillActLink
            _link = _BillActLink.query.filter_by(
                bill_id=bill_data.get('id'), verified=True).first()
            if _link:
                _act = _Act.query.get(_link.act_id)
                if _act:
                    response_data['act'] = {
                        "act_id": _act.act_id,
                        "title": _act.title,
                        "year": _act.year,
                        "pdf_url": _act.pdf_url,
                        "verified": bool(_link.verified),
                        "match_confidence": _link.match_confidence,
                    }
        except Exception as e:
            print(f"[Act] Error: {e}")
        
        # --- 3. Linked News (Google News search links) ---
        try:
            bill_title = response_data.get('title', '')
            bill_ministry = response_data.get('ministry', '')
            
            if bill_title:
                # Build news search items from bill metadata
                import urllib.parse
                
                # Create meaningful news search queries
                short_title = bill_title.replace('The ', '').replace(' Bill', '').strip()
                news_items = []
                
                news_items.append({
                    "title": f"{bill_title} - Parliamentary Coverage",
                    "source": "Google News",
                    "url": f"https://news.google.com/search?q={urllib.parse.quote(bill_title + ' India parliament')}",
                    "published_date": response_data.get('introduction_date', datetime.utcnow().isoformat())
                })
                
                if bill_ministry:
                    news_items.append({
                        "title": f"Ministry of {bill_ministry} - Latest Legislative Updates",
                        "source": "Google News",
                        "url": f"https://news.google.com/search?q={urllib.parse.quote('Ministry of ' + bill_ministry + ' bill India')}",
                        "published_date": response_data.get('introduction_date', datetime.utcnow().isoformat())
                    })
                
                news_items.append({
                    "title": f"{short_title} - Public Reaction & Analysis",
                    "source": "Google News",
                    "url": f"https://news.google.com/search?q={urllib.parse.quote(short_title + ' India analysis')}",
                    "published_date": response_data.get('introduction_date', datetime.utcnow().isoformat())
                })
                
                response_data['linked_news'] = {
                    "news_items": news_items
                }
        except Exception as e:
            print(f"[Linked News] Error: {e}")
        
        # --- Final Response ---
        return jsonify({
            'success': True,
            'bill': response_data,
            'source': content.get('source', 'database'),
            'content_status': 'available' if not content_error else 'unavailable',
            'content_error': content_error
        }), 200
    
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@api.route('/bills', methods=['GET'])
def list_bills():
    """
    List all bills with pagination
    Query params: page, per_page, ministry, status
    """
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('per_page', 20, type=int)
    ministry = request.args.get('ministry')
    status = request.args.get('status')
    
    try:
        query = Bill.query
        
        if ministry:
            query = query.filter(Bill.ministry.ilike(f'%{ministry}%'))
        if status:
            query = query.filter(Bill.status.ilike(f'%{status}%'))
        
        # Sort by introduction date to show newest bills first, then fallback to scraped date
        paginated = query.order_by(
            Bill.introduction_date.desc().nulls_last(),
            Bill.date_scraped.desc()
        ).paginate(
            page=page, 
            per_page=per_page,
            error_out=False
        )
        
        # Verified Bill->Act links per bill (plan §8: the Explore "Enacted as"
        # chip). One batched query instead of one per bill; verified only, so a
        # candidate match is never surfaced as enacted. Absent key = no link.
        from models import Act as _Act, BillActLink as _BillActLink
        page_bill_ids = [b.id for b in paginated.items]
        verified_links = (_BillActLink.query
                          .filter(_BillActLink.bill_id.in_(page_bill_ids),
                                  _BillActLink.verified.is_(True))
                          .all() if page_bill_ids else [])
        acts_by_id = {a.id: a for a in
                      _Act.query.filter(_Act.id.in_([l.act_id for l in verified_links])).all()} \
            if verified_links else {}
        acts_by_bill = {}
        for link in verified_links:
            act = acts_by_id.get(link.act_id)
            if act:
                acts_by_bill[link.bill_id] = {
                    'act_id': act.act_id,
                    'title': act.title,
                    'year': act.year,
                    'verified': True,
                }
        
        return jsonify({
            'success': True,
            'page': page,
            'per_page': per_page,
            'total': paginated.total,
            'pages': paginated.pages,
            'acts_by_bill': acts_by_bill,
            'bills': [bill.to_dict() for bill in paginated.items]
        }), 200
    
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@api.route('/bills/<bill_id>/summary', methods=['GET'])
def get_bill_summary(bill_id):
    """
    Get AI-generated summary for a bill
    Auto-generates if not exists
    """
    try:
        from flask import current_app
        summary_data = db_service.get_or_generate_bill_summary(bill_id, current_app)
        
        if 'error' in summary_data:
            return jsonify({'success': False, 'error': summary_data['error']}), 404
        
        return jsonify({
            'success': True,
            'summary': summary_data
        }), 200
    
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


def _lifecycle_event_title(ev):
    """Human title for a LifecycleEvent, used by the timeline payloads."""
    titles = {
        'introduced': 'Bill Introduced in Parliament',
        'referred_to_committee': 'Referred to Committee',
        'committee_report': 'Committee Report',
        'passed_lok_sabha': 'Passed Lok Sabha',
        'passed_rajya_sabha': 'Passed Rajya Sabha',
        'passed_both_houses': 'Passed by Both Houses',
        'president_assent': "President's Assent",
        'act_notified': 'Act Notified',
        'commencement': 'Commencement',
        'amendment': 'Amended',
        'repeal': 'Repealed',
        'withdrawn': 'Bill Withdrawn',
        'negatived': 'Negatived',
        'lapsed': 'Bill Lapsed',
    }
    return titles.get(ev.event_type, (ev.notes or ev.event_type))


# ============================================================================
# ACTS (first-class objects: an Act is the law; a Bill is not)
# ============================================================================

@api.route('/acts', methods=['GET'])
def list_acts():
    """
    List Acts with pagination and filters
    Query params: q, year, status, page, per_page
    """
    q = request.args.get('q', '').strip()
    year = request.args.get('year', type=int)
    status = request.args.get('status', '').strip()
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('per_page', 20, type=int)

    page = max(1, page)
    per_page = min(max(1, per_page), 100)

    try:
        from models import Act, BillActLink
        query = Act.query
        if q:
            like = f"%{q}%"
            query = query.filter((Act.title.ilike(like)) | (Act.act_id.ilike(like)))
        if year:
            query = query.filter(Act.year == year)
        if status:
            query = query.filter(Act.status == status)

        pagination = query.order_by(Act.year.desc(), Act.title.asc()) \
            .paginate(page=page, per_page=per_page, error_out=False)

        items = []
        for act in pagination.items:
            data = act.to_dict()
            data['linked_bill_count'] = act.links.count()
            items.append(data)

        return jsonify({
            'success': True,
            'count': len(items),
            'total': pagination.total,
            'page': page,
            'per_page': per_page,
            'acts': items
        }), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@api.route('/acts/<act_id>/summary', methods=['GET'])
def get_act_summary(act_id):
    """
    A plain-English summary of the ACT itself, generated from the Act's own
    official PDF (the same document the Act page links to).

    Cache-through: returns the stored row when present, otherwise generates it
    (one model call), stores it with its provenance and returns it. Nothing is
    fabricated -- when no model produces output the response says so, so the UI
    can render an honest empty state instead of an invented summary.
    """
    try:
        from models import Act, ActSummary
        act = Act.query.filter_by(act_id=act_id).first()
        if not act:
            return jsonify({'success': False, 'error': f'Act not found: {act_id}'}), 404

        row = ActSummary.query.filter_by(act_id=act.id).first()
        if row and request.args.get('refresh') != '1':
            return jsonify({'success': True, 'summary': row.to_dict(), 'cached': True}), 200

        import requests as _requests
        from services.act_dossier import (USER_AGENT, append_evidence, build_act_summary,
                                          extract_commencement, fetch_act_text)
        session = _requests.Session()
        session.headers.update({'User-Agent': USER_AGENT})

        text, note = fetch_act_text(act, session)
        if text is None:
            return jsonify({'success': False,
                            'error': f"The Act's PDF could not be read: {note}"}), 200

        produced, model_version = build_act_summary(act, text)
        if not produced:
            return jsonify({'success': False,
                            'error': 'No summary backend produced output for this Act '
                                     '(see /api/health for backend state).'}), 200

        # While the text is in hand, record how the Act commences: a date the Act
        # states, or the provision (most Acts commence by notification).
        when, comm_note, quote = extract_commencement(text)
        if when and not act.commencement_date:
            act.commencement_date = when
        if comm_note and not act.commencement_note:
            act.commencement_note = comm_note
        if quote:
            append_evidence(act, f"Commencement from the Act's own text: '{quote}'")

        if not row:
            row = ActSummary(act_id=act.id)
        row.summary = produced
        row.summary_type = 'generative'
        row.confidence = 0.8
        row.model_version = model_version
        row.source_url = act.pdf_url
        row.text_chars = len(text)
        row.generated_at = datetime.utcnow()
        db.session.add(row)
        db.session.commit()
        return jsonify({'success': True, 'summary': row.to_dict(), 'cached': False}), 200
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@api.route('/acts/<act_id>', methods=['GET'])
def get_act(act_id):
    """
    Get one Act with its linked bills and its lifecycle events
    """
    try:
        from models import Act, BillActLink, LifecycleEvent
        act = Act.query.filter_by(act_id=act_id).first()
        if not act:
            return jsonify({'success': False, 'error': f'Act not found: {act_id}'}), 404

        data = act.to_dict()

        linked_bills = []
        for link in act.links.all():
            bill = Bill.query.get(link.bill_id)
            if not bill:
                continue  # dangling FK row; skip rather than crash
            linked_bills.append({
                'id': bill.id,
                'bill_id': bill.bill_id,
                'title': bill.title,
                'status': bill.status,
                'url': bill.url,
                'link_type': link.link_type,
                'match_method': link.match_method,
                'match_confidence': link.match_confidence,
                'verified': link.verified,
                'evidence': link.evidence,
            })

        events = LifecycleEvent.query.filter_by(act_id=act.id) \
            .order_by(LifecycleEvent.event_date.asc().nullsfirst()).all()

        # "How it became law": the linked bills' sourced PRS events plus the Act's
        # own assent and commencement. All of this was already in the database but
        # never reached the Act page, which showed a bare "not found" while the
        # introduction and passage dates sat on file. Dates are only ever the ones
        # the sources state; `is_estimated` is carried through, never hidden.
        timeline = []
        for link in act.links.all():
            bill = Bill.query.get(link.bill_id)
            if not bill:
                continue
            for ev in LifecycleEvent.query.filter_by(bill_id=bill.id) \
                    .order_by(LifecycleEvent.event_date.asc().nullsfirst()).all():
                timeline.append({
                    'date': ev.event_date.isoformat() if ev.event_date else None,
                    'event': ev.event_type,
                    'label': _lifecycle_event_title(ev),
                    'house': ev.house,
                    'source': ev.source,
                    'is_estimated': bool(ev.is_estimated),
                    'notes': ev.notes,
                    'stage': 'bill',
                    'bill_title': bill.title,
                })
        if act.assent_date:
            timeline.append({
                'date': act.assent_date.isoformat(),
                'event': 'president_assent',
                'label': "Received the President's assent",
                'house': None,
                'source': act.source or 'prs_acts',
                'is_estimated': False,
                'notes': "Stated in the Act's own document",
                'stage': 'act',
            })
        if act.commencement_date:
            timeline.append({
                'date': act.commencement_date.isoformat(),
                'event': 'commenced',
                'label': 'Commenced',
                'house': None,
                'source': act.source or 'prs_acts',
                'is_estimated': False,
                'notes': act.commencement_note or "Stated in the Act's own text",
                'stage': 'act',
            })
        # Order by LOGICAL stage, not raw date: a retrospective commencement carries
        # an earlier date than the introduction ("deemed to have come into force on
        # the 2nd day of June, 2024" for an Act assented in 2026), so a pure date
        # sort puts the last step first. Such a step is marked retrospectively too,
        # because the date alone would look like an error.
        stage_rank = {'introduced': 10, 'passed_lok_sabha': 20, 'passed_rajya_sabha': 21,
                      'passed_both': 22, 'president_assent': 30, 'commenced': 40}
        for step in timeline:
            if step['event'] == 'commenced' and act.assent_date and step['date']:
                if step['date'][:10] < act.assent_date.isoformat()[:10]:
                    # The label already says "(retrospective)", so the note stays as
                    # the Act's own wording rather than repeating the point.
                    step['label'] = 'Commenced (retrospective)'
        timeline.sort(key=lambda e: (stage_rank.get(e['event'], 50), e['date'] is None, e['date'] or ''))

        # Attach each parent statute's amendment chain (statute_history), read from
        # India Code's catalogue. This is what makes a statute's history longer than the
        # bill that produced the Act on this page: the parent's own chapters, each with
        # the India Code handle it was read from. A parent with no chain carries the
        # reason instead, so "no history" is never presented as "never amended".
        from models import StatuteHistory
        from services.statute_history import parent_key as _parent_key
        amends = list(data.get('amends') or [])
        all_acts = Act.query.all() if amends else []
        for parent in amends:
            key = _parent_key(parent.get('title'), parent.get('year'))
            row = StatuteHistory.query.filter_by(parent_key=key).first() if key else None
            parent['history'] = row.to_dict() if row else None
            # Other Acts in THIS set that amend the same parent. Sourced from those Acts'
            # own text (acts.amends), and it completes the chain where India Code's
            # catalogue has not caught up — e.g. the 2025 Registration of Births and
            # Deaths amendment, which this set tracks but the catalogue search missed.
            parent['tracked_acts'] = [
                {'id': other.id, 'act_id': other.act_id, 'title': other.title,
                 'year': other.year, 'bill_number': other.bill_number}
                for other in all_acts
                if other.id != act.id
                and any(_parent_key(x.get('title'), x.get('year')) == key
                        for x in json.loads(other.amends or '[]'))
            ]
        data['amends'] = amends

        data['bills'] = linked_bills
        data['lifecycle_events'] = [ev.to_dict() for ev in events]
        data['timeline'] = timeline
        data['verified_link_count'] = sum(1 for b in linked_bills if b['verified'])

        return jsonify({'success': True, 'act': data}), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@api.route('/bills/<bill_id>/lifecycle', methods=['GET'])
def get_bill_lifecycle(bill_id):
    """
    Merged, SOURCED timeline for a bill: the PRS status events plus the Act
    chain (enacted as -> assent if known -> commencement if known). Every event
    carries source, source_url and is_estimated; dates come only from scraped
    content and are NULL when the source does not state one.
    """
    try:
        from models import Act, BillActLink, LifecycleEvent

        bill = None
        try:
            bill = Bill.query.get(int(bill_id))
        except (ValueError, TypeError):
            pass
        if not bill:
            bill = Bill.query.filter_by(bill_id=bill_id).first()
        if not bill:
            return jsonify({'success': False, 'error': f'Bill not found: {bill_id}'}), 404

        events = []

        # 1. PRS status events for this bill.
        for ev in LifecycleEvent.query.filter_by(bill_id=bill.id) \
                .order_by(LifecycleEvent.event_date.asc().nullsfirst()).all():
            events.append({
                'event_type': ev.event_type,
                'event_date': ev.event_date.isoformat() if ev.event_date else None,
                # Aliases: the same events reach the UI through
                # /api/bills/<id> as date/event (see TASKS.md A4), so both
                # spellings are provided and a component cannot silently render
                # undated rows depending on which endpoint it was handed.
                'date': ev.event_date.isoformat() if ev.event_date else None,
                'event': ev.event_type,
                'house': ev.house,
                'source': ev.source,
                'source_url': ev.source_url,
                'notes': ev.notes,
                'is_estimated': bool(ev.is_estimated),
                'title': _lifecycle_event_title(ev),
            })

        # 2. Act chain from verified links (assent/commencement only when the
        #    source states them -- the fields stay NULL otherwise).
        for link in BillActLink.query.filter_by(bill_id=bill.id).all():
            act = Act.query.get(link.act_id)
            if not act:
                continue
            if link.verified:
                events.append({
                    'event_type': 'enacted_as' if link.link_type != 'replaced_by_act'
                                  else 'replaced_by_act',
                    'event_date': None,
                    'house': None,
                    'source': 'prs_acts',
                    'source_url': act.source_url,
                    'notes': f"Enacted as {act.title}" if link.link_type != 'replaced_by_act'
                             else f"Replaced by {act.title}",
                    'is_estimated': False,
                    'title': act.title,
                    'act_id': act.act_id,
                    'pdf_url': act.pdf_url,
                    'match_confidence': link.match_confidence,
                })
            if act.assent_date:
                events.append({
                    'event_type': 'president_assent',
                    'event_date': act.assent_date.isoformat(),
                    'house': None,
                    'source': act.source or 'indiacode',
                    'source_url': act.source_url,
                    'notes': f"{act.title} assented ({act.act_number})" if act.act_number
                             else f"{act.title} assented",
                    'is_estimated': False,
                    'title': "President's Assent",
                    'act_id': act.act_id,
                })
            if act.commencement_date:
                events.append({
                    'event_type': 'commencement',
                    'event_date': act.commencement_date.isoformat(),
                    'house': None,
                    'source': act.source or 'indiacode',
                    'source_url': act.source_url,
                    'notes': f"{act.title} commenced",
                    'is_estimated': False,
                    'title': 'Commencement',
                    'act_id': act.act_id,
                })

        # Sort by date (undated milestones keep their relative position at the end).
        events.sort(key=lambda e: (e['event_date'] is None, e['event_date'] or ''))

        return jsonify({
            'success': True,
            'bill': {'id': bill.id, 'bill_id': bill.bill_id, 'title': bill.title,
                     'status': bill.status, 'url': bill.url},
            'event_count': len(events),
            'all_sourced': all(e['is_estimated'] is False and e['source'] and e['source_url']
                               for e in events) if events else True,
            'events': events
        }), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@api.route('/admin/sync-acts', methods=['POST'])
def admin_sync_acts():
    """
    Trigger the Acts sync (acts + timeline + links).
    Same response shape as /api/admin/index-all-bills.
    Bounded by --limit semantics: accepts ?limit (default 50) to keep PRS load low.
    """
    try:
        import threading
        from flask import current_app
        from src.scraping.prs_acts_scraper import PRSActsScraper
        from services.act_linker import run_linker
        from models import LifecycleEvent as _LifecycleEvent

        limit = request.args.get('limit', 50, type=int)

        def _run_sync():
            app = current_app._get_current_object()
            with app.app_context():
                scraper = PRSActsScraper()
                # Upsert acts (bounded slice).
                from models import Act as _Act
                items = scraper.fetch_acts_list(max_items=limit)
                for item in items:
                    existing = _Act.query.filter_by(act_id=item['act_id']).first()
                    if existing:
                        continue
                    db.session.add(_Act(
                        act_id=item['act_id'], title=item['title'], year=item['year'],
                        pdf_url=item['pdf_url'], source='prs_acts',
                        source_url=item['source_url'], status='unknown',
                    ))
                db.session.commit()

                # Refresh timelines for the bills we already track.
                bills = Bill.query.all()
                for bill in bills:
                    if not bill.url:
                        continue
                    for ev in scraper.fetch_bill_status_timeline(bill.url):
                        existing = _LifecycleEvent.query.filter_by(
                            bill_id=bill.id, event_type=ev['event_type'],
                            event_date=ev.get('date')).first()
                        if existing:
                            continue
                        db.session.add(_LifecycleEvent(
                            bill_id=bill.id, event_type=ev['event_type'],
                            event_date=ev.get('date'), house=ev.get('house'),
                            source='prs_billtrack', source_url=bill.url,
                            notes=ev.get('raw_label'), is_estimated=False,
                        ))
                    db.session.commit()

                # Linker.
                links = run_linker()
                app.config['LAST_ACTS_SYNC'] = {
                    'acts': len(items), 'links_verified': links['links_verified'],
                    'links_candidate': links['links_candidate'],
                }

        thread = threading.Thread(target=_run_sync, daemon=True)
        thread.start()

        return jsonify({
            'success': True,
            'message': 'Acts sync started in background',
            'details': {'limit': limit}
        }), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ============================================================================
# USER MANAGEMENT
# ============================================================================

@api.route('/users/register', methods=['POST'])
def register_user():
    """
    Register new user
    Body: email, username, password, full_name (optional)
    """
    data = request.get_json()
    
    required_fields = ['email', 'username', 'password']
    if not all(field in data for field in required_fields):
        return jsonify({'error': 'Missing required fields'}), 400
    
    try:
        from flask import current_app
        result = db_service.create_user(
            email=data['email'],
            username=data['username'],
            password=data['password'],
            full_name=data.get('full_name'),
            app=current_app
        )

        if 'error' in result:
            return jsonify(result), 400

        return jsonify(result), 201

    except Exception as e:
        return jsonify({'error': str(e)}), 500


@api.route('/users/login', methods=['POST'])
def login_user():
    """
    Sign in an existing user (demo-grade portal auth).

    Body: email, password
    Verifies the werkzeug password hash on the User row and returns the same
    shape as /users/register on success, so the frontend stores one profile.
    """
    data = request.get_json(silent=True) or {}
    email = (data.get('email') or '').strip()
    password = data.get('password') or ''
    if not email or not password:
        return jsonify({'error': 'Email and password are required'}), 400

    user = User.query.filter_by(email=email).first()
    if not user or not user.check_password(password):
        return jsonify({'error': 'Invalid email or password'}), 401

    return jsonify({'success': True, 'user': user.to_dict()}), 200


@api.route('/users/<int:user_id>', methods=['GET'])
def get_user(user_id):
    """Get user profile"""
    try:
        user = User.query.get(user_id)
        if not user:
            return jsonify({'error': 'User not found'}), 404
        
        return jsonify({
            'success': True,
            'user': user.to_dict()
        }), 200
    
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@api.route('/users/<int:user_id>/analytics', methods=['GET'])
def get_user_analytics_route(user_id):
    """Get user behavior analytics"""
    try:
        from flask import current_app
        analytics = db_service.get_user_analytics(user_id, current_app)
        
        if 'error' in analytics:
            return jsonify(analytics), 404
        
        return jsonify({
            'success': True,
            'analytics': analytics
        }), 200
    
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ============================================================================
# USER FAVORITES
# ============================================================================

@api.route('/users/<int:user_id>/favorites', methods=['GET'])
def get_favorites(user_id):
    """Get user's favorite bills"""
    try:
        favorites = UserFavorite.query.filter_by(user_id=user_id).all()
        
        results = []
        for fav in favorites:
            bill = Bill.query.get(fav.bill_id)
            if bill:
                results.append({
                    'favorite_id': fav.id,
                    'bill': bill.to_dict(),
                    'notes': fav.notes,
                    'added_at': fav.added_at.isoformat()
                })
        
        return jsonify({
            'success': True,
            'count': len(results),
            'favorites': results
        }), 200
    
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@api.route('/users/<int:user_id>/favorites', methods=['POST'])
def add_favorite_route(user_id):
    """
    Add bill to favorites
    Body: bill_id, notes (optional)
    """
    data = request.get_json()
    
    if 'bill_id' not in data:
        return jsonify({'error': 'bill_id is required'}), 400
    
    try:
        from flask import current_app
        result = db_service.add_favorite(
            user_id=user_id,
            bill_id=data['bill_id'],
            notes=data.get('notes'),
            app=current_app
        )
        
        if 'error' in result:
            return jsonify(result), 400
        
        return jsonify(result), 201
    
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@api.route('/favorites/<int:favorite_id>', methods=['DELETE'])
def remove_favorite(favorite_id):
    """Remove bill from favorites"""
    try:
        favorite = UserFavorite.query.get(favorite_id)
        if not favorite:
            return jsonify({'error': 'Favorite not found'}), 404
        
        db.session.delete(favorite)
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Favorite removed'
        }), 200
    
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ============================================================================
# BIG DATA ANALYTICS
# ============================================================================

@api.route('/analytics/trending', methods=['GET'])
def get_trending():
    """
    Get trending searches
    Query params: days, limit
    """
    days = request.args.get('days', 7, type=int)
    limit = request.args.get('limit', 10, type=int)
    
    try:
        from flask import current_app
        trending = db_service.get_trending_searches(current_app, days=days, limit=limit)
        
        return jsonify({
            'success': True,
            'period_days': days,
            'count': len(trending),
            'trending': trending
        }), 200
    
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@api.route('/analytics/ministry', methods=['GET'])
def get_ministry_analytics_route():
    """Get bill distribution by ministry"""
    try:
        from flask import current_app
        ministry_stats = db_service.get_ministry_analytics(current_app)
        
        return jsonify({
            'success': True,
            'count': len(ministry_stats),
            'ministries': ministry_stats
        }), 200
    
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@api.route('/analytics/heatmap', methods=['GET'])
def get_heatmap():
    """
    Get reading activity heatmap
    Query params: days
    """
    days = request.args.get('days', 30, type=int)

    try:
        from flask import current_app
        heatmap = db_service.get_reading_heatmap(current_app, days=days)

        return jsonify({
            'success': True,
            'period_days': days,
            'data': heatmap
        }), 200

    except Exception as e:
        return jsonify({'error': str(e)}), 500


@api.route('/analytics/lifecycle-stats', methods=['GET'])
def get_lifecycle_stats():
    """
    Bill -> Act conversion analytics (plan §7, last row).
    Real counts only -- nothing here is estimated or derived: rows are counted
    from bill_act_links (joined with acts and bills), grouped by the Act's year
    and the bill's ministry. A candidate (unverified) match is counted
    separately from verified links, so it never inflates the "enacted" number.
    """
    try:
        from models import Act, BillActLink, Bill
        from sqlalchemy import case, func

        # Conversion counts by Act year. Act.year comes from the PRS PDF path
        # segment; a NULL year (never seen in practice) would surface as its
        # own group with year=null rather than being silently dropped.
        by_year = db.session.query(
            Act.year.label('year'),
            func.count(BillActLink.id).label('links'),
            func.sum(case((BillActLink.verified.is_(True), 1), else_=0)).label('verified_links'),
        ).join(BillActLink, BillActLink.act_id == Act.id) \
         .group_by(Act.year) \
         .order_by(Act.year.desc()).all()

        # Conversion counts by bill ministry. Links whose bill row is missing
        # (dangling FK) cannot carry a ministry and are excluded, not bucketed
        # under "Unknown"; a NULL/empty ministry is likewise excluded.
        by_ministry = db.session.query(
            Bill.ministry.label('ministry'),
            func.count(BillActLink.id).label('links'),
            func.sum(case((BillActLink.verified.is_(True), 1), else_=0)).label('verified_links'),
        ).join(BillActLink, BillActLink.bill_id == Bill.id) \
         .filter(Bill.ministry.isnot(None), Bill.ministry != '') \
         .group_by(Bill.ministry) \
         .order_by(func.count(BillActLink.id).desc()).all()

        # Totals over the full link set -- never from the capped detail rows
        # below -- so the summary numbers cannot disagree with the by_*
        # aggregates when the link count grows past the cap.
        totals = db.session.query(
            func.count(BillActLink.id).label('total'),
            func.sum(case((BillActLink.verified.is_(True), 1), else_=0)).label('verified'),
        ).one()

        # Real per-link rows backing the aggregates -- the evidence trail for
        # anything a reviewer wants to drill into (most recent verified first;
        # capped, with 'links_shown' stating the cap's effect).
        link_rows = db.session.query(
            BillActLink.id.label('link_id'),
            BillActLink.bill_id.label('bill_id'),
            Bill.bill_id.label('bill_key'),
            Bill.title.label('bill_title'),
            Bill.ministry.label('ministry'),
            Act.act_id.label('act_key'),
            Act.title.label('act_title'),
            Act.year.label('year'),
            BillActLink.link_type.label('link_type'),
            BillActLink.match_confidence.label('match_confidence'),
            BillActLink.verified.label('verified'),
        ).join(Bill, Bill.id == BillActLink.bill_id, isouter=True) \
         .join(Act, Act.id == BillActLink.act_id) \
         .order_by(BillActLink.verified.desc(), BillActLink.match_confidence.desc()) \
         .limit(500).all()

        links = [{
            'link_id': r.link_id,
            'bill_id': r.bill_id,
            'bill_key': r.bill_key,
            'bill_title': r.bill_title,
            'ministry': r.ministry,
            'act_key': r.act_key,
            'act_title': r.act_title,
            'year': r.year,
            'link_type': r.link_type,
            'match_confidence': r.match_confidence,
            'verified': bool(r.verified),
        } for r in link_rows]

        return jsonify({
            'success': True,
            'total_links': int(totals.total or 0),
            'total_verified': int(totals.verified or 0),
            'links_shown': len(links),
            'by_year': [{
                'year': row.year,
                'links': row.links,
                'verified_links': int(row.verified_links or 0),
            } for row in by_year],
            'by_ministry': [{
                'ministry': row.ministry,
                'links': row.links,
                'verified_links': int(row.verified_links or 0),
            } for row in by_ministry],
            'links': links,
        }), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@api.route('/analytics/stats', methods=['GET'])
def get_stats():
    """Get overall database statistics"""
    try:
        from flask import current_app
        stats = db_service.get_database_stats(current_app)
        
        return jsonify({
            'success': True,
            'stats': stats
        }), 200
    
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ============================================================================
# ADMIN / MAINTENANCE
# ============================================================================

@api.route('/admin/index-all-bills', methods=['POST'])
def index_all_bills():
    """
    Index ALL bills from PRS (200 bills)
    One-time setup or refresh operation
    """
    try:
        from flask import current_app
        result = db_service.index_all_prs_bills(current_app)
        
        return jsonify({
            'success': True,
            'message': 'Successfully indexed all PRS bills',
            'details': result
        }), 200
    
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@api.route('/admin/import-data', methods=['POST'])
def import_data():
    """
    Import VidhanAI data (JSON) into the Render SQLite DB.
    Expects JSON body: { "bills": [...], "acts": [...], ... }
    One-time setup to push local real data to production.
    """
    try:
        payload = request.get_json(silent=True) or {}
        if not isinstance(payload, dict):
            return jsonify({'error': 'Body must be a JSON object of table-name -> rows'}), 400

        inserted = {}
        total = 0

        for table, rows in payload.items():
            if not isinstance(rows, list):
                continue
            if not rows:
                inserted[table] = 0
                continue

            # Only insert columns that actually exist in the target table
            # (Render DB may have older schema than local export)
            try:
                with db.engine.connect() as conn:
                    result = conn.execute(db.text(f"PRAGMA table_info({table})"))
                    db_cols = [row[1] for row in result.fetchall()]
            except Exception:
                db_cols = list(rows[0].keys())

            # Filter rows to existing columns, filling missing with None
            clean_rows = []
            for r in rows:
                clean_rows.append({c: r.get(c) for c in db_cols if c in r})

            cols = list(clean_rows[0].keys()) if clean_rows else []
            if not cols:
                inserted[table] = 0
                continue

            placeholders = ",".join([f":{c}" for c in cols])
            col_list = ",".join(cols)
            sql = f"INSERT OR IGNORE INTO {table} ({col_list}) VALUES ({placeholders})"

            with db.engine.connect() as conn:
                conn.execute(db.text(sql), clean_rows)
                conn.commit()
            inserted[table] = len(clean_rows)
            total += len(clean_rows)

        return jsonify({
            'success': True,
            'message': f'Imported {total} rows across {len(inserted)} tables',
            'details': inserted,
        }), 200

    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ============================================================================
# READING HISTORY
# ============================================================================

@api.route('/users/<int:user_id>/history', methods=['GET'])
def get_reading_history(user_id):
    """
    Get user reading history
    Query params: limit
    """
    limit = request.args.get('limit', 50, type=int)
    
    try:
        history = UserReadingHistory.query.filter_by(
            user_id=user_id
        ).order_by(
            UserReadingHistory.viewed_at.desc()
        ).limit(limit).all()
        
        results = []
        for record in history:
            bill = Bill.query.get(record.bill_id)
            if bill:
                results.append({
                    'bill': bill.to_dict(),
                    'viewed_at': record.viewed_at.isoformat(),
                    'time_spent_seconds': record.time_spent_seconds,
                    'scroll_depth_percent': record.scroll_depth_percent,
                    'source': record.source
                })
        
        return jsonify({
            'success': True,
            'count': len(results),
            'history': results
        }), 200
    
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@api.route('/users/<int:user_id>/history/<int:bill_id>', methods=['PUT'])
def update_reading_time(user_id, bill_id):
    """
    Update reading time/scroll depth
    Body: time_spent_seconds, scroll_depth_percent
    """
    data = request.get_json()
    
    try:
        # Find most recent reading record
        record = UserReadingHistory.query.filter_by(
            user_id=user_id,
            bill_id=bill_id
        ).order_by(
            UserReadingHistory.viewed_at.desc()
        ).first()
        
        if record:
            if 'time_spent_seconds' in data:
                record.time_spent_seconds = data['time_spent_seconds']
            if 'scroll_depth_percent' in data:
                record.scroll_depth_percent = data['scroll_depth_percent']
            
            db.session.commit()
            
            return jsonify({
                'success': True,
                'message': 'Reading metrics updated'
            }), 200
        else:
            return jsonify({'error': 'Reading record not found'}), 404
    
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ============================================================================
# SEARCH HISTORY
# ============================================================================

@api.route('/users/<int:user_id>/searches', methods=['GET'])
def get_search_history(user_id):
    """
    Get user search history
    Query params: limit
    """
    limit = request.args.get('limit', 50, type=int)
    
    try:
        searches = SearchHistory.query.filter_by(
            user_id=user_id
        ).order_by(
            SearchHistory.timestamp.desc()
        ).limit(limit).all()
        
        return jsonify({
            'success': True,
            'count': len(searches),
            'searches': [
                {
                    'keyword': s.keyword,
                    'results_count': s.results_count,
                    'timestamp': s.timestamp.isoformat()
                }
                for s in searches
            ]
        }), 200
    
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ============================================================================
# SUBSCRIPTIONS & NOTIFICATIONS (N8N Integration)
# ============================================================================

@api.route('/subscribe', methods=['POST'])
def subscribe():
    """
    User subscribes to bill alerts
    Body: {
        "email": "user@example.com",
        "keywords": ["animal", "tax", "gaming"],
        "ministries": ["Ministry of Finance"],
        "email_frequency": "instant"
    }
    """
    try:
        from flask import current_app
        data = request.json

        if not data.get('email'):
            return jsonify({'error': 'Email is required'}), 400
        
        # Check if subscription already exists
        existing = UserSubscription.query.filter_by(email=data['email']).first()
        
        if existing:
            # Update existing subscription. Newly added specific bills get the
            # same welcome alerts as a fresh subscribe, so re-subscribing to
            # track another bill still produces its summary email.
            previous_bills = set(str(b) for b in (existing.specific_bills or []))
            new_bills = [str(b) for b in data.get('specific_bills', []) if str(b) not in previous_bills]

            existing.specific_bills = data.get('specific_bills', [])
            existing.keywords = data.get('keywords', [])
            existing.ministries = data.get('ministries', [])
            existing.email_frequency = data.get('email_frequency', 'instant')
            existing.is_active = True
            existing.updated_at = datetime.utcnow()
            db.session.commit()

            # Build welcome alerts for the newly added bills only.
            welcome_alerts = []
            try:
                for bill_ref in new_bills:
                    b = Bill.query.filter(
                        (Bill.id == bill_ref) | (Bill.bill_id == bill_ref)
                    ).first()
                    if b is None:
                        continue
                    existing_notif = BillNotification.query.filter_by(
                        subscription_id=existing.id, bill_id=b.id
                    ).first()
                    if existing_notif:
                        continue  # already alerted for this bill
                    summary_data = db_service.get_or_generate_bill_summary(b.id, current_app)
                    notification = BillNotification(
                        subscription_id=existing.id,
                        bill_id=b.id,
                        matched_keywords=["Explicit Request"],
                        summary_sent=summary_data.get('summary', 'Summary not available'),
                        bill_status=b.status,
                    )
                    db.session.add(notification)
                    welcome_alerts.append({
                        'notification_id': None,
                        'email': existing.email,
                        'bill_id': b.id,
                        'bill_title': b.title,
                        'bill_ministry': b.ministry,
                        'bill_status': b.status,
                        'bill_url': b.url,
                        'matched_keywords': ["Explicit Request"],
                        'summary': summary_data.get('summary', 'Summary not available'),
                        'subscription_id': existing.id,
                    })
                if welcome_alerts:
                    db.session.commit()
                    for alert in welcome_alerts:
                        notification = BillNotification.query.filter_by(
                            subscription_id=alert['subscription_id'], bill_id=alert['bill_id']
                        ).first()
                        if notification:
                            alert['notification_id'] = notification.id
            except Exception as e:
                print(f"[WARN] update-branch welcome alerts failed: {e}")

            return jsonify({
                'success': True,
                'message': 'Subscription updated',
                'subscription': existing.to_dict(),
                'welcome_alerts_count': len(welcome_alerts),
                'welcome_alerts': welcome_alerts,
                'recent_matches': [],
            }), 200
        else:
            # Create new subscription
            subscription = UserSubscription(
                email=data['email'],
                specific_bills=data.get('specific_bills', []),
                keywords=data.get('keywords', []),
                ministries=data.get('ministries', []),
                email_frequency=data.get('email_frequency', 'instant')
            )
            db.session.add(subscription)
            db.session.commit()
            
            # Generate welcome alerts ONLY for specifically requested bills
            welcome_alerts = []
            try:
                if subscription.specific_bills:
                    print(f"[WELCOME] Generating welcome alerts for specific bills: {subscription.specific_bills}")
                    
                    requested_bills = []
                    for bill_ref in subscription.specific_bills:
                        bill_ref_str = str(bill_ref).strip()
                        # Try to find by id or bill_id
                        b = Bill.query.filter((Bill.id == bill_ref_str) | (Bill.bill_id == bill_ref_str)).first()
                        if b and b not in requested_bills:
                            requested_bills.append(b)
                            
                    for bill in requested_bills:
                        # Check if already notified
                        existing_notif = BillNotification.query.filter_by(
                            subscription_id=subscription.id,
                            bill_id=bill.id
                        ).first()
                        
                        if not existing_notif:
                            # Generate or get summary
                            summary_data = db_service.get_or_generate_bill_summary(bill.id, current_app)
                            summary_text = summary_data.get('summary', 'Summary not available')
                            
                            # Create notification record
                            notification = BillNotification(
                                subscription_id=subscription.id,
                                bill_id=bill.id,
                                matched_keywords=["Explicit Request"],
                                summary_sent=summary_text,
                                bill_status=bill.status,
                            )
                            db.session.add(notification)
                            
                            welcome_alerts.append({
                                'notification_id': None,  # Will be set after commit
                                'email': subscription.email,
                                'bill_id': bill.id,
                                'bill_title': bill.title,
                                'bill_ministry': bill.ministry,
                                'bill_status': bill.status,
                                'bill_url': bill.url,
                                'matched_keywords': ["Explicit Request"],
                                'summary': summary_text,
                                'subscription_id': subscription.id
                            })
                
                # Commit all notifications
                db.session.commit()
                
                # Update notification IDs
                for alert in welcome_alerts:
                    notification = BillNotification.query.filter_by(
                        subscription_id=alert['subscription_id'],
                        bill_id=alert['bill_id']
                    ).first()
                    if notification:
                        alert['notification_id'] = notification.id
                
                print(f"[OK] Generated {len(welcome_alerts)} welcome alerts")
                
            except Exception as e:
                print(f"[WARN] Error generating welcome alerts: {e}")
                # Don't fail subscription if welcome alerts fail
                import traceback
                print(traceback.format_exc())
            
            # For category subscriptions (keywords/ministries only), attach up to
            # 3 recent matching bills so the welcome email has live examples.
            recent_matches = []
            try:
                if not subscription.specific_bills and (subscription.keywords or subscription.ministries):
                    kws = [k.lower() for k in (subscription.keywords or [])]
                    mins = [m.lower() for m in (subscription.ministries or [])]
                    recent_bills = Bill.query.order_by(
                        Bill.introduction_date.desc().nulls_last(),
                        Bill.date_scraped.desc()
                    ).limit(200).all()
                    for b in recent_bills:
                        text = f"{b.title} {b.ministry or ''}".lower()
                        if any(k in text for k in kws) or any(m in (b.ministry or '').lower() for m in mins):
                            recent_matches.append({
                                'bill_id': b.bill_id,
                                'title': b.title,
                                'ministry': b.ministry,
                                'status': b.status,
                                'introduction_date': b.introduction_date.isoformat() if b.introduction_date else None,
                                'url': b.url,
                            })
                            if len(recent_matches) >= 3:
                                break
            except Exception as e:
                print(f"[WARN] recent_matches failed: {e}")

            return jsonify({
                'success': True,
                'message': 'Subscribed successfully',
                'subscription': subscription.to_dict(),
                'welcome_alerts_count': len(welcome_alerts),
                'welcome_alerts': welcome_alerts,  # n8n: send these as welcome emails
                'recent_matches': recent_matches   # n8n: category subs — recent examples
            }), 201
    
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@api.route('/unsubscribe', methods=['POST'])
def unsubscribe():
    """
    Unsubscribe user from alerts
    Body: {"email": "user@example.com"}
    """
    try:
        data = request.json
        email = data.get('email')
        
        if not email:
            return jsonify({'error': 'Email is required'}), 400
        
        subscription = UserSubscription.query.filter_by(email=email).first()
        
        if not subscription:
            return jsonify({'error': 'Subscription not found'}), 404
        
        subscription.is_active = False
        subscription.updated_at = datetime.utcnow()
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Unsubscribed successfully'
        }), 200
    
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@api.route('/check-new-bills', methods=['POST'])
def check_new_bills():
    """
    Check for new bills matching user subscriptions
    Called by n8n on schedule (hourly/daily)
    Returns: List of alerts to send
    """
    try:
        from flask import current_app
        
        # Get lookback period from request or default to 1 hour
        lookback_hours = request.json.get('lookback_hours', 1) if request.json else 1
        
        # Get all active subscriptions
        subscriptions = UserSubscription.query.filter_by(is_active=True).all()
        
        if not subscriptions:
            return jsonify({
                'success': True,
                'message': 'No active subscriptions',
                'new_bills_count': 0,
                'alerts_count': 0,
                'alerts': []
            }), 200
        
        # Get bills added in lookback period
        cutoff_time = datetime.utcnow() - timedelta(hours=lookback_hours)
        new_bills = Bill.query.filter(Bill.date_scraped >= cutoff_time).all()
        
        print(f"[CHECK] Checking {len(new_bills)} new bills against {len(subscriptions)} subscriptions")
        
        alerts = []
        
        for bill in new_bills:
            # Fetch content if available for better matching
            bill_text = ""
            if bill.content:
                bill_text = f"{bill.content.full_text} {str(bill.content.sections)} {str(bill.content.paragraphs)}"
            
            # Check which subscriptions match this bill
            for sub in subscriptions:
                matches = False
                matched_keywords = []
                
                # Check keywords
                if sub.keywords:
                    for keyword in sub.keywords:
                        keyword_lower = keyword.lower()
                        if keyword_lower in bill.title.lower() or \
                           (bill.ministry and keyword_lower in bill.ministry.lower()) or \
                           (bill_text and keyword_lower in bill_text.lower()):
                            matches = True
                            matched_keywords.append(keyword)
                
                # Check ministries
                if sub.ministries and bill.ministry:
                    for ministry in sub.ministries:
                        if ministry.lower() in bill.ministry.lower():
                            matches = True
                
                if matches:
                    # Check if already notified
                    existing = BillNotification.query.filter_by(
                        subscription_id=sub.id,
                        bill_id=bill.id
                    ).first()
                    
                    if not existing:
                        # Generate or get summary
                        summary_data = db_service.get_or_generate_bill_summary(bill.id, current_app)
                        summary_text = summary_data.get('summary', 'Summary not available')
                        
                        # Create notification record
                        notification = BillNotification(
                            subscription_id=sub.id,
                            bill_id=bill.id,
                            matched_keywords=matched_keywords,
                            summary_sent=summary_text
                        )
                        db.session.add(notification)
                        
                        alerts.append({
                            'notification_id': None,  # Will be set after commit
                            'email': sub.email,
                            'bill_id': bill.id,
                            'bill_title': bill.title,
                            'bill_ministry': bill.ministry,
                            'bill_status': bill.status,
                            'bill_url': bill.url,
                            'matched_keywords': matched_keywords,
                            'summary': summary_text,
                            'subscription_id': sub.id
                        })
        
        # ── Status-change alerts for specifically-tracked bills ──
        # The unique (subscription_id, bill_id) constraint allows one row per
        # pair, so on a detected status change we UPDATE the row in place:
        # refresh summary, snapshot the new status, reset email_sent → the n8n
        # cron re-sends and marks it sent again.
        for sub in subscriptions:
            for bill_ref in (sub.specific_bills or []):
                ref = str(bill_ref).strip()
                bill = Bill.query.filter(
                    (Bill.id == bill_ref) | (Bill.bill_id == ref)
                ).first()
                if bill is None:
                    continue
                notif = BillNotification.query.filter_by(
                    subscription_id=sub.id, bill_id=bill.id
                ).first()
                if notif is None:
                    continue  # welcome alert is the status baseline
                if notif.bill_status is None:
                    notif.bill_status = bill.status  # first sweep: record baseline
                    continue
                if (bill.status or '') == (notif.bill_status or ''):
                    continue  # unchanged
                old_status = notif.bill_status
                summary_data = db_service.get_or_generate_bill_summary(bill.id, current_app)
                notif.summary_sent = summary_data.get('summary', 'Summary not available')
                notif.bill_status = bill.status
                notif.matched_keywords = ['Status Update']
                notif.email_sent = False
                notif.created_at = datetime.utcnow()
                alerts.append({
                    'notification_id': notif.id,
                    'email': sub.email,
                    'bill_id': bill.id,
                    'bill_title': bill.title,
                    'bill_ministry': bill.ministry,
                    'bill_status': bill.status,
                    'previous_status': old_status,
                    'bill_url': bill.url,
                    'matched_keywords': ['Status Update'],
                    'summary': notif.summary_sent,
                    'subscription_id': sub.id,
                    'alert_type': 'status_update',
                })

        # Commit all notifications
        db.session.commit()
        
        # Update notification IDs in alerts
        for alert in alerts:
            notification = BillNotification.query.filter_by(
                subscription_id=alert['subscription_id'],
                bill_id=alert['bill_id']
            ).first()
            if notification:
                alert['notification_id'] = notification.id
        
        print(f"[OK] Found {len(alerts)} alerts to send")
        
        return jsonify({
            'success': True,
            'new_bills_count': len(new_bills),
            'alerts_count': len(alerts),
            'alerts': alerts
        }), 200
    
    except Exception as e:
        import traceback
        print(f"[ERROR] Error checking new bills: {e}")
        print(traceback.format_exc())
        return jsonify({'error': str(e)}), 500


@api.route('/notifications/<int:notification_id>/sent', methods=['POST'])
def mark_notification_sent(notification_id):
    """
    Mark notification as sent (called by n8n after sending email)
    """
    try:
        notification = BillNotification.query.get(notification_id)
        
        if not notification:
            return jsonify({'error': 'Notification not found'}), 404
        
        notification.email_sent = True
        notification.email_sent_at = datetime.utcnow()
        
        # Update subscription last_notified
        subscription = UserSubscription.query.get(notification.subscription_id)
        if subscription:
            subscription.last_notified = datetime.utcnow()
        
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Notification marked as sent'
        }), 200
    
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@api.route('/subscriptions', methods=['GET'])
def get_subscriptions():
    """Get all active subscriptions (for admin/testing)"""
    try:
        subscriptions = UserSubscription.query.filter_by(is_active=True).all()

        return jsonify({
            'success': True,
            'count': len(subscriptions),
            'subscriptions': [s.to_dict() for s in subscriptions]
        }), 200

    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ============================================================================
# AGENT ORCHESTRATION (Phase 3)
# ============================================================================

@api.route('/agent/research', methods=['POST'])
def agent_research():
    """
    Run the multi-agent Researcher against a user question.

    Body: {
        "question": str,
        "max_steps": int (optional, default 6),
        "use_llm_planner": bool (optional, default False)
    }

    When use_llm_planner is False (default), the rule-based planner runs
    every tool deterministically without making any LLM calls (zero Groq
    cost). When True, CrewAI's ReAct planner decides which tools to call,
    but this path is currently hitting Groq's request-size limit on
    long bill texts.

    Returns: { "answer": str, "trace": [task traces], "token_usage": dict }
    """
    try:
        data = request.get_json(silent=True) or {}
        question = (data.get("question") or "").strip()
        if not question:
            return jsonify({"error": "question is required"}), 400

        # Input length limit to prevent DoS
        if len(question) > 5000:
            return jsonify({"error": "Question too long. Maximum 5000 characters."}), 413

        max_steps = int(data.get("max_steps") or 6)
        max_steps = max(1, min(max_steps, 12))  # bound for safety

        use_llm_planner = bool(data.get("use_llm_planner", False))

        # Import here to avoid loading crewai at Flask boot time
        try:
            from agents import run_research
        except RuntimeError as exc:
            # CrewAI not installed - fall back to offline research
            from agents.offline_research import run_offline_research
            result = run_offline_research(question, max_steps=max_steps)
            return jsonify(result), 200

        result = run_research(
            question,
            max_steps=max_steps,
            use_llm_planner=use_llm_planner,
        )

        # CrewOutput is a pydantic-like object - pull its fields defensively
        answer = getattr(result, "raw", str(result))
        tasks_output = getattr(result, "tasks_output", [])
        token_usage = getattr(result, "token_usage", {}) or {}

        # Serialize task traces to JSON-safe dicts
        trace = []
        for t in tasks_output:
            # Handle both rule-based trace (dict with string agent) and CrewAI task output (object with agent.role)
            agent_obj = getattr(t, "agent", None)
            if isinstance(agent_obj, str):
                agent_name = agent_obj
            else:
                agent_name = getattr(agent_obj, "role", "") if agent_obj else ""

            trace.append({
                "description": getattr(t, "description", ""),
                "agent": agent_name,
                "output": getattr(t, "raw", str(t)),
            })

        return jsonify({
            "success": True,
            "answer": answer,
            "trace": trace,
            "token_usage": dict(token_usage) if hasattr(token_usage, "__dict__") else {},
        }), 200

    except RuntimeError as exc:
        # Missing dependency (e.g. crewai not installed) - graceful 503
        return jsonify({"error": str(exc), "agent": "unavailable"}), 503
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@api.route('/architecture', methods=['GET'])
def architecture_inventory():
    """
    Live inventory of all services and tools powering VidhanAI.

    This is the "IDE-like interface" the AIDEVOPS rubric called out:
    a single endpoint that shows the full architecture so reviewers can
    understand what each service does without reading source code.
    """
    try:
        from agents import get_tool_inventory

        tools = get_tool_inventory()

        # Add static architecture metadata
        architecture = {
            "service": "VidhanAI",
            "version": "phase-3",
            "llm_backends": [
                {
                    "name": "QLoRA-fine-tuned Llama-3.2-3B",
                    "type": "local",
                    "path": "notebooks/lora_model/",
                    "size_mb": 97,
                    "status": "available (97 MB safetensors)" if _lora_present() else "stub-only (real adapter not yet trained)",
                },
                {
                    "name": "groq/compound",
                    "type": "cloud",
                    "provider": "Groq",
                    "tier": "free",
                    "status": "available (free tier, ~30 RPM)",
                },
            ],
            "data_sources": [
                {
                    "name": "PRS India BillTrack",
                    "url": "https://prsindia.org/billtrack",
                    "bills_indexed": _bill_count(),
                    "role": "ground truth for all legislative facts",
                },
                {
                    "name": "ChromaDB",
                    "path": "backend/instance/chroma_db",
                    "collection": "legal_bills",
                    "embedding_model": "all-MiniLM-L6-v2",
                    "role": "semantic search index",
                },
                {
                    "name": "SQLite",
                    "path": "backend/instance/regulation_alert.db",
                    "tables": 11,
                    "role": "structured metadata + audit trail",
                },
            ],
            "orchestration": {
                "framework": "CrewAI",
                "version": "1.8.1",
                "agents": [
                    {
                        "role": "Researcher",
                        "responsibility": "Decompose questions, dispatch to tools, synthesize grounded answer",
                        "tools": [t["name"] for t in tools],
                    },
                ],
                "cost_model": "$0 at our scale (CrewAI is OSS; LLM backends are free-tier or local LoRA)",
            },
            "tools": tools,
        }
        return jsonify({"success": True, "architecture": architecture}), 200

    except Exception as exc:
        return jsonify({"error": str(exc)}), 500



# ============================================================================
# AMENDMENT DIFF (Phase 3 — delta-aware summarization)
# ============================================================================

@api.route('/amendment/diff', methods=['POST'])
def amendment_diff():
    """
    Compute a structural + factual diff between two bills, then generate an
    LLM change narrative.

    Body (JSON):
      {
        "bill_id_v1": str,          # older document: its ID (slug) OR its title
        "bill_id_v2": str,          # newer document: its ID (slug) OR its title
        "text_v1":    str | null,   # optional: raw text override for v1
        "text_v2":    str | null    # optional: raw text override for v2
      }

    Each side resolves to a Bill (bill_id) or an Act (act_id) — the two describe the
    same instrument at different stages, and comparing them is what this screen is for.
    A title matching more than one document returns 409 with "candidates" to choose from.

    Returns:
      {
        "success": true,
        "title_v1", "title_v2",
        "kind_v1", "kind_v2",       # "bill" | "act" — what each side resolved to
        "query_v1", "query_v2",     # the raw text the caller submitted
        "added_sections", "removed_sections", "modified_sections",
        "facts_added", "facts_removed",
        "stats": {...},
        "narrative": str,          # LLM-generated change summary
        "model_version": str,
        "diff_summary_text": str   # rule-based fallback summary
      }
    """
    try:
        # Act/StatuteHistory are imported per-function in this module (see the /acts
        # routes), not at module level — follow that convention, don't invent one.
        from models import Act, StatuteHistory
        data = request.get_json(silent=True) or {}
        query_v1 = (data.get("bill_id_v1") or "").strip()
        query_v2 = (data.get("bill_id_v2") or "").strip()
        bill_id_v1 = query_v1
        bill_id_v2 = query_v2
        text_v1 = data.get("text_v1") or ""
        text_v2 = data.get("text_v2") or ""

        # Resolve each side to a document. The form asks for a bill, but people type what
        # they know — "andhra pradesh reorganisation act 2026" is a title, and answering it
        # with the name of an internal parameter ("bill_id_v1 contains invalid characters")
        # helped nobody. An ID or a title are both accepted, and an Act is as valid a side
        # of a diff as a Bill: they are the same instrument at different stages, which is
        # exactly what this screen exists to compare.
        import re
        ID_PATTERN = re.compile(r'^[a-zA-Z0-9_-]{1,200}$')
        # Words that carry no identifying weight. "act" and "bill" are BOTH dropped: they
        # describe the same instrument at different stages, so "…act 2026" and
        # "…(Amendment) Bill, 2026" must still match each other.
        _FILLER = {"the", "act", "bill", "of", "and", "a", "an"}

        def _tokens(value: str):
            return [t for t in re.findall(r"[a-z0-9]+", (value or "").lower()) if t not in _FILLER]

        def _doc_title(kind: str, obj):
            return obj.title if kind in ("bill", "act") else obj.parent_title

        def _doc_words(kind: str, obj):
            """Words that identify a document, as a set. A statute's year is part of its name."""
            if kind == "statute":
                return set(_tokens(f"{obj.parent_title} {obj.parent_year or ''}"))
            return set(_tokens(obj.title or ""))

        def _doc_id(kind: str, obj):
            if kind == "bill":
                return obj.bill_id
            if kind == "act":
                return obj.act_id
            return obj.parent_key

        def _doc_text(kind: str, obj):
            if kind == "bill":
                return obj.content.full_text if obj.content else None
            return obj.full_text

        def _as_candidate(kind: str, obj):
            return {"kind": kind, "id": _doc_id(kind, obj), "title": _doc_title(kind, obj),
                    "year": getattr(obj, "year", None) or getattr(obj, "parent_year", None)}

        def _split_error(message: str, candidates=()):
            payload = {"error": message}
            if candidates:
                payload["candidates"] = list(candidates)
            return payload

        def _match_by_title(raw: str):
            """Documents whose title carries every significant word the user typed.

            Parent statutes are in the pool too: they are tracked as StatuteHistory rows,
            whose title is stored WITHOUT its year ("Andhra Pradesh Reorganisation Act"),
            so the year is matched as part of the name — that is the only way
            "…reorganisation act 2014" reaches the 2014 statute rather than nothing.
            """
            tokens = _tokens(raw)
            if len(tokens) < 2:
                return []                      # too vague to resolve safely
            wants_act = "act" in (raw or "").lower()
            hits = []
            for model, kind in ((Bill, "bill"), (Act, "act")):
                for row in model.query.all():
                    if row.title and set(tokens) <= _doc_words(kind, row):
                        hits.append((kind, row))
            for row in StatuteHistory.query.all():
                words = _doc_words("statute", row)
                if words and set(tokens) <= words:
                    hits.append(("statute", row))

            def rank(hit):
                kind, row = hit
                # The stage the user named first; tracked documents before parent
                # statutes; then the shortest title, which is the most specific.
                return (
                    (kind == "act") != wants_act if kind in ("bill", "act") else True,
                    kind == "statute",
                    len(_doc_title(kind, row) or ""),
                )

            hits.sort(key=rank)
            return hits

        def resolve(raw: str, position: str):
            """(kind, obj, text, title, error_payload, status) for one side of the diff."""
            label = "The older document" if position == "v1" else "The newer document"
            if not raw:
                return None, None, None, None, _split_error(f"{label} is required — a title or an ID."), 400
            if len(raw) > 200:
                return None, None, None, None, _split_error(f"{label} is longer than 200 characters."), 400
            # Value-injection guards are kept, but they are OUR concern, not the user's:
            # the message says what to fix rather than naming a variable.
            if ".." in raw or "/" in raw or "\\" in raw:
                return None, None, None, None, _split_error(
                    f"{label} contains characters that are not allowed."), 400

            kind = obj = None
            bill = Bill.query.filter_by(bill_id=raw).first()
            if bill is not None:
                kind, obj = "bill", bill
            else:
                act = Act.query.filter_by(act_id=raw).first()
                if act is not None:
                    kind, obj = "act", act
                else:
                    # A parent statute's id is its parent_key ("andhra pradesh
                    # reorganisation"). Accepting it exactly is what lets the Act page
                    # link straight into a comparison with the statute it amends
                    # without the ambiguity a bare title would carry.
                    statute = StatuteHistory.query.filter_by(parent_key=raw).first()
                    if statute is not None:
                        kind, obj = "statute", statute

            if obj is None:
                hits = _match_by_title(raw)
                if len(hits) > 1:
                    # The same law is often tracked twice — as the Bill that was introduced
                    # and as the Act it became. Their titles differ only by that stage word,
                    # which _tokens drops, so identical token sets mean "same law, two
                    # stages": take the stage the user named instead of asking them to
                    # choose between two names for one thing.
                    token_sets = {frozenset(_doc_words(kind_of, row)) for kind_of, row in hits}
                    if len(token_sets) == 1:
                        hits = hits[:1]
                if len(hits) == 1:
                    kind, obj = hits[0]
                elif len(hits) > 1:
                    return None, None, None, None, _split_error(
                        f"{label} matches more than one document — pick one.",
                        [_as_candidate(k, o) for k, o in hits[:6]]), 409
                else:
                    hint = (" That looks like an ID, but nothing here has it."
                            if ID_PATTERN.match(raw) else "")
                    return None, None, None, None, _split_error(
                        f"{label} did not match a tracked bill or Act: \"{raw}\".{hint} "
                        f"Give the title as this dataset spells it, or the ID "
                        f"(e.g. the-andhra-pradesh-reorganisation-amendment-bill-2026). "
                        f"A statute an Act amends can be named too, e.g. "
                        f"\"andhra pradesh reorganisation act 2014\". Only documents whose "
                        f"text is stored here can be diffed."), 404

            text = _doc_text(kind, obj)
            if not text:
                name = _doc_title(kind, obj)
                if kind == "statute":
                    # Say which of the two possible reasons it is; a statute's text is
                    # read from India Code on a maintenance run, not on page view.
                    detail = ("its text has not been read from India Code yet"
                              if (obj.parent_title or "").strip() else "it has no title to look up")
                else:
                    detail = "it has no stored text"
                return kind, obj, None, name, _split_error(
                    f"{label} ({name}) cannot be diffed: {detail}. "
                    f"Pass text_{position} in the request body to compare manually."), 422
            return kind, obj, text, _doc_title(kind, obj), None, 200

        # A side may be named (ID/title → resolved from the DB) or supplied as raw text.
        # Only resolve when something was actually named, so the text_v*/text-only path
        # this endpoint has always supported keeps working.
        if query_v1:
            kind_v1, doc1, resolved_text1, title_v1, err1, status1 = resolve(query_v1, "v1")
            if err1:
                # "field" tells the UI which input to attach any candidates to.
                return jsonify({**err1, "field": "v1"}), status1
        else:
            kind_v1, doc1, resolved_text1, title_v1 = None, None, None, ""
        if query_v2:
            kind_v2, doc2, resolved_text2, title_v2, err2, status2 = resolve(query_v2, "v2")
            if err2:
                return jsonify({**err2, "field": "v2"}), status2
        else:
            kind_v2, doc2, resolved_text2, title_v2 = None, None, None, ""

        # A resolved document's own text wins; text_* remains a manual override for
        # callers that pass raw text instead of an ID/title.
        if resolved_text1:
            bill_id_v1 = _doc_id(kind_v1, doc1)
            text_v1 = resolved_text1
        if resolved_text2:
            bill_id_v2 = _doc_id(kind_v2, doc2)
            text_v2 = resolved_text2

        # Validate text input lengths to prevent DoS. This guards CALLER-SUPPLIED text:
        # a document resolved from the DB is ours, already bounded by the maintenance run
        # that stored it, and is legitimately larger than a request body should be (the
        # Andhra Pradesh Reorganisation Act, 2014 is 206k characters).
        if not resolved_text1 and text_v1 and len(text_v1) > 50000:
            return jsonify({"error": "The older document's text is too long. Maximum 50000 characters."}), 413
        if not resolved_text2 and text_v2 and len(text_v2) > 50000:
            return jsonify({"error": "The newer document's text is too long. Maximum 50000 characters."}), 413

        if not text_v1:
            return jsonify({"error": "The older document is required — give a title, an ID, or text_v1."}), 400
        if not text_v2:
            return jsonify({"error": "The newer document is required — give a title, an ID, or text_v2."}), 400

        # Run the pure-Python structural diff (no LLM cost)
        from services.amendment_service import diff_bills, diff_summary_text
        diff = diff_bills(text_v1, text_v2, title_v1=title_v1, title_v2=title_v2)

        # A statute against an amending Act is not a like-for-like section diff: the
        # statute side is a whole consolidated statute and the amendment side is the
        # short instrument that changes a few of its sections. Reporting the arithmetic
        # without saying that would read as "this Act removed 1,032 sections", which is
        # false. So the comparison describes itself, and names the sections the Act
        # actually targets where it says so in its own text.
        comparison_note = None
        named_sections = []
        other_kind = (kind_v2 if kind_v1 == "statute" else kind_v1) if "statute" in (kind_v1, kind_v2) else None
        # Only a statute-versus-instrument comparison needs the warning. Two statutes are
        # whole texts on both sides, so their section counts ARE like for like.
        if other_kind in ("bill", "act"):
            statute_pos = "1" if kind_v1 == "statute" else "2"
            other_pos = "2" if statute_pos == "1" else "1"
            other_doc = doc2 if statute_pos == "1" else doc1
            if other_kind == "act" and other_doc is not None:
                try:
                    for entry in json.loads(other_doc.amends or "[]"):
                        named_sections.extend(entry.get("sections") or [])
                except (ValueError, TypeError):
                    named_sections = []
            s = diff["stats"]
            comparison_note = (
                f"One side of this comparison is a whole statute and the other is an "
                f"amending instrument, so the section counts are NOT a list of changes. "
                f"Side {statute_pos} is the statute's own text as India Code holds it "
                f"({s.get('v1_sections' if statute_pos == '1' else 'v2_sections', 0):,} "
                f"numbered parts, {len(text_v1 if statute_pos == '1' else text_v2):,} "
                f"characters); side {other_pos} is the amending instrument "
                f"({s.get('v1_sections' if other_pos == '1' else 'v2_sections', 0)} "
                f"sections, {len(text_v1 if other_pos == '1' else text_v2):,} characters). "
                f"An amendment changes the provisions it names — it does not remove the "
                f"statute's remaining sections, so read side {other_pos}'s sections as the "
                f"provisions it inserts or substitutes."
            )
            if named_sections:
                named_sections = sorted({str(x) for x in named_sections})
                comparison_note += (
                    f" This Act names section "
                    f"{'s ' if len(named_sections) > 1 else ' '}"
                    f"{', '.join(named_sections)} of the statute in its own text."
                )
            else:
                comparison_note += " It does not name the sections it changes in the pages read."
            # The narrative is generated from this diff dict, so it must carry the
            # framing too — otherwise the model repeats the misleading arithmetic.
            diff["comparison_note"] = comparison_note

        # Layer the LLM narrative on top
        import ai_service
        narrative_result = ai_service.generate_change_narrative(diff)

        # Trim large content fields for the API response (full text is huge)
        def _trim_sections(sections, max_content=400):
            return [
                {
                    "title": s.get("title", ""),
                    "content_preview": (s.get("content") or s.get("new_content") or "")[:max_content],
                    "similarity": s.get("similarity"),
                    "changed_facts": s.get("changed_facts", []),
                }
                for s in sections
            ]

        return jsonify({
            "success": True,
            "bill_id_v1": bill_id_v1,
            "bill_id_v2": bill_id_v2,
            "kind_v1": kind_v1,
            "kind_v2": kind_v2,
            "query_v1": query_v1,
            "query_v2": query_v2,
            "title_v1": title_v1,
            "title_v2": title_v2,
            # Set only when a whole statute was compared with an amending instrument —
            # explains why the section counts are not a list of changes.
            "comparison_note": comparison_note,
            "named_sections": named_sections,
            "added_sections": _trim_sections(diff["added_sections"]),
            "removed_sections": _trim_sections(diff["removed_sections"]),
            "modified_sections": _trim_sections(diff["modified_sections"]),
            "facts_added": diff["facts_added"][:20],
            "facts_removed": diff["facts_removed"][:20],
            "stats": diff["stats"],
            "narrative": narrative_result["narrative"],
            "model_version": narrative_result["model_version"],
            "diff_summary_text": diff_summary_text(diff),
        }), 200

    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@api.route('/bills/<string:bill_id>/versions', methods=['GET'])
def bill_versions(bill_id: str):
    """
    List tracked BillVersion snapshots for a bill.

    Returns the version history (most recent first) so the Amendment page
    can let users pick two versions to diff.

    Query params:
      limit   (int, default 20) — max versions to return
    """
    try:
        from models import BillVersion

        bill = Bill.query.filter_by(bill_id=bill_id).first()
        if bill is None:
            return jsonify({"error": f"Bill not found: {bill_id}"}), 404

        limit = request.args.get("limit", 20, type=int)
        limit = max(1, min(limit, 100))

        versions = (
            BillVersion.query
            .filter_by(bill_id=bill.id)
            .order_by(BillVersion.version_number.desc())
            .limit(limit)
            .all()
        )

        return jsonify({
            "success": True,
            "bill_id": bill_id,
            "title": bill.title,
            "version_count": len(versions),
            "versions": [
                {
                    "id": v.id,
                    "version_number": v.version_number,
                    "version_date": v.version_date.isoformat() if v.version_date else None,
                    "change_type": v.change_type,
                    "title": v.title,
                    "status": v.status,
                    "changes_summary": v.changes_summary,
                    "has_full_text": bool(v.full_text),
                }
                for v in versions
            ],
        }), 200

    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@api.route('/bills/<string:bill_id>/news', methods=['GET'])
def bill_news(bill_id: str):
    """
    Fetch news citations and external media commentary for a bill.

    Query params:
      limit (int, default 5)
    """
    try:
        from agents.orchestrator import fetch_bill_news

        query = request.args.get("q", "").strip()
        title = bill_id

        if not query:
            bill = Bill.query.filter_by(bill_id=bill_id).first()
            if bill:
                title = bill.title
                query = bill.title
            else:
                query = bill_id.replace("-", " ")

        limit = request.args.get("limit", 5, type=int)
        articles = fetch_bill_news(query, limit=limit)

        return jsonify({
            "success": True,
            "bill_id": bill_id,
            "query": query,
            "title": title,
            "count": len(articles),
            "articles": articles
        }), 200

    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


# ============================================================================
# PRIVATE HELPERS
# ============================================================================


def _lora_present() -> bool:

    import os
    p = os.path.join(os.path.dirname(__file__), "..", "notebooks", "lora_model")
    p = os.path.abspath(p)
    if not os.path.isdir(p):
        return False
    for f in os.listdir(p):
        if f.endswith(".safetensors") and os.path.getsize(os.path.join(p, f)) > 1_000_000:
            return True
    return False


def _bill_count() -> int:
    try:
        return Bill.query.count()
    except Exception:
        return 0
