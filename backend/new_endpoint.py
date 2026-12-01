@api.route('/bills/<bill_id>/news-analysis', methods=['GET'])
def get_bill_news_analysis(bill_id):
    """Get multi-source news analysis for a bill"""
    try:
        from models import Bill, BillNewsAnalysis
        from agents.orchestrator import fetch_bill_news_enhanced
        from agents.groq_llm import make_llm
        import json
    
        bill = Bill.query.get_or_404(bill_id)
        analysis = BillNewsAnalysis.query.filter_by(bill_id=bill.id).first()
    
        if not analysis:
            # Generate on-demand
            articles = fetch_bill_news_enhanced(bill.title, limit=15)
            if articles:
                # Prepare article text for LLM
                article_lines = []
                for i, a in enumerate(articles):
                    title = a.get('title', '')
                    source = a.get('source', '')
                    link = a.get('link', '')
                    article_lines.append(f"{i+1}. \"{title}\" (Source: {source}, Link: {link})")
                article_text = "\n".join(article_lines)
            
                prompt = f"""Analyze these news articles about: {bill.title}

{article_text}

Return ONLY valid JSON with this exact structure:
{{
  "consensus": "2-3 sentence synthesis of overall conclusion from ALL articles",
  "sentiment": {{"positive": N, "negative": N, "neutral": N}},
  "key_points": [
    {{"point": "Major point of agreement or disagreement", "type": "agreement|disagreement", "supporting_sources": ["source1", "source2"]}}
  ]
}}

Rules:
- Treat ALL sources equally - no source is more credible than another
- Count sentiment across ALL articles based on headline tone
- Identify 3-5 key points where sources AGREE or DISAGREE
- Each key_point must list which sources support it
- Be concise, factual, no editorializing
- No extra text outside JSON"""
            
                llm = make_llm('fast', 'analyze_bill_news')
                resp = llm.call([{'role': 'user', 'content': prompt}])
            
                try:
                    parsed = json.loads(resp)
                    # Count sources
                    source_counts = {}
                    for a in articles:
                        src = a.get('source', 'Unknown')
                        source_counts[src] = source_counts.get(src, 0) + 1
                    sources_list = [{'name': k, 'count': v} for k, v in source_counts.items()]
                
                    analysis = BillNewsAnalysis(
                        bill_id=bill.id,
                        consensus_conclusion=parsed.get('consensus', ''),
                        sentiment_positive=parsed.get('sentiment', {}).get('positive', 0),
                        sentiment_negative=parsed.get('sentiment', {}).get('negative', 0),
                        sentiment_neutral=parsed.get('sentiment', {}).get('neutral', 0),
                        source_count=len(source_counts),
                        sources=sources_list,
                        key_points=parsed.get('key_points', []),
                        raw_articles=articles,
                        model_version="ollama/llama3.2:3b"
                    )
                    db.session.add(analysis)
                    db.session.commit()
                except json.JSONDecodeError:
                    # Fallback
                    analysis = BillNewsAnalysis(
                        bill_id=bill.id,
                        consensus_conclusion=f"Found {len(articles)} articles about {bill.title} from multiple sources.",
                        sentiment_positive=0,
                        sentiment_negative=0,
                        sentiment_neutral=len(articles),
                        source_count=len(articles),
                        sources=[],
                        key_points=[],
                        raw_articles=articles,
                        model_version="ollama/llama3.2:3b"
                    )
                    db.session.add(analysis)
                    db.session.commit()
    
        return jsonify({
            'success': True,
            'analysis': analysis.to_dict()
        }), 200
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500