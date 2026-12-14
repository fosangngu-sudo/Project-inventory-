@app.route('/api/ai-assistant', methods=['POST'])
def ai_assistant():
    import time
    d = request.get_json()
    query = d.get('query', '').strip()
    if not query:
        return jsonify({'error': 'Query is required'}), 400
    if not AI_API_KEY:
        return jsonify({'error': 'AI assistant not configured yet'}), 500

    items = InventoryItem.query.filter(InventoryItem.quantity > 0).all()
    stock = "\n".join([f"- {i.name}: {i.quantity} in stock, ${i.price:.2f} ({i.category})"
                       for i in items]) or "No items currently in stock."

    system = (
        "You are a friendly, helpful store assistant for an inventory/online shop. "
        "Help customers find products, answer questions about stock, prices, and categories. "
        "Be concise, polite, and only use the provided stock list.\n\n"
        f"Current Stock:\n{stock}"
    )

    # Retry up to 4 times with backoff
    last_error = None
    for attempt in range(4):
        try:
            client = OpenAI(api_key=AI_API_KEY, base_url=AI_BASE_URL)
            r = client.chat.completions.create(
                model=AI_MODEL,
                messages=[{"role": "system", "content": system},
                          {"role": "user", "content": query}],
                max_tokens=250
            )
            return jsonify({'reply': r.choices[0].message.content}), 200
        except Exception as e:
            last_error = str(e)
            time.sleep(2 ** attempt)  # 1s, 2s, 4s, 8s

    return jsonify({'error': f'AI error after retries: {last_error}'}), 500
