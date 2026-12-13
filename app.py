import os
import requests
from flask import Flask, request, jsonify, render_template, redirect, url_for, flash
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, login_required, logout_user, current_user
from werkzeug.security import generate_password_hash, check_password_hash
from openai import OpenAI

app = Flask(__name__)
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'change-this-in-production')
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///inventory.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
db = SQLAlchemy(app)

login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = 'login'

GMAIL_USER = os.environ.get('GMAIL_USER', '')
AI_API_KEY = os.environ.get('AI_API_KEY', '')
AI_BASE_URL = os.environ.get('AI_BASE_URL', 'https://api.openai.com/v1')
AI_MODEL = os.environ.get('AI_MODEL', 'gpt-4o-mini')

# --- DATABASE MODELS ---
class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(100), unique=True, nullable=False)
    password_hash = db.Column(db.String(200), nullable=False)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

class InventoryItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    quantity = db.Column(db.Integer, default=0)
    price = db.Column(db.Float, default=0.0)
    category = db.Column(db.String(50), default='General')

    def to_dict(self):
        return {
            'id': self.id,
            'name': self.name,
            'quantity': self.quantity,
            'price': self.price,
            'category': self.category
        }

@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

with app.app_context():
    db.create_all()
    # Create default admin user if it doesn't exist
    if not User.query.filter_by(username='admin').first():
        admin = User(username='admin')
        admin.set_password('password123')
        db.session.add(admin)
        db.session.commit()

# --- ROUTES ---
@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('index'))
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        user = User.query.filter_by(username=username).first()
        if user and user.check_password(password):
            login_user(user)
            return redirect(url_for('index'))
        else:
            flash('Invalid username or password')
    return render_template('login.html')

@app.route('/logout')
@login_required
def logout():
    logout_user()
    return redirect(url_for('login'))

@app.route('/')
@login_required
def index():
    items = InventoryItem.query.all()
    return render_template('index.html', items=items)

@app.route('/contact')
@login_required
def contact_page():
    return render_template('contact.html')

@app.route('/api/items', methods=['GET'])
@login_required
def get_items():
    return jsonify([item.to_dict() for item in InventoryItem.query.all()])

@app.route('/api/items', methods=['POST'])
@login_required
def add_item():
    data = request.get_json()
    if not data or not data.get('name'):
        return jsonify({'error': 'Name is required'}), 400
    item = InventoryItem(
        name=data['name'],
        quantity=int(data.get('quantity', 0)),
        price=float(data.get('price', 0)),
        category=data.get('category', 'General')
    )
    db.session.add(item)
    db.session.commit()
    return jsonify(item.to_dict()), 201

@app.route('/api/items/<int:item_id>', methods=['PUT', 'DELETE'])
@login_required
def update_or_delete_item(item_id):
    item = InventoryItem.query.get_or_404(item_id)
    if request.method == 'DELETE':
        db.session.delete(item)
        db.session.commit()
        return jsonify({'message': 'Deleted'}), 200
    data = request.get_json()
    item.name = data.get('name', item.name)
    item.quantity = int(data.get('quantity', item.quantity))
    item.price = float(data.get('price', item.price))
    item.category = data.get('category', item.category)
    db.session.commit()
    return jsonify(item.to_dict()), 200

@app.route('/api/contact', methods=['POST'])
@login_required
def contact_via_brevo():
    data = request.get_json()
    user_name = data.get('name', '')
    user_email = data.get('email', '')
    user_message = data.get('message', '')

    if not user_name or not user_email or not user_message:
        return jsonify({'error': 'All fields are required'}), 400
    if not os.environ.get('BREVO_API_KEY'):
        return jsonify({'error': 'Email not configured on server'}), 500

    url = "https://api.brevo.com/v3/smtp/email"
    headers = {
        "accept": "application/json",
        "api-key": os.environ.get('BREVO_API_KEY'),
        "content-type": "application/json"
    }
    payload = {
        "sender": {"name": "Inventory Contact Form", "email": GMAIL_USER},
        "to": [{"email": GMAIL_USER, "name": "Admin"}],
        "subject": f"Inventory Contact Form: {user_name}",
        "htmlContent": f"<p><strong>From:</strong> {user_name} &lt;{user_email}&gt;</p><p><strong>Message:</strong><br>{user_message}</p>"
    }

    try:
        response = requests.post(url, json=payload, headers=headers)
        if response.status_code == 201:
            return jsonify({'message': 'Email sent successfully!'}), 200
        else:
            return jsonify({'error': f'Brevo Error: {response.text}'}), 500
    except Exception as e:
        return jsonify({'error': f'Email failed: {str(e)}'}), 500

@app.route('/api/ai-assistant', methods=['POST'])
@login_required
def ai_assistant():
    data = request.get_json()
    user_query = data.get('query', '')
    if not user_query:
        return jsonify({'error': 'Query is required'}), 400
    if not AI_API_KEY:
        return jsonify({'error': 'AI not configured on server'}), 500

    items = InventoryItem.query.all()
    inventory_context = "\n".join(
        [f"- {i.name}: {i.quantity} units @ ${i.price} (Category: {i.category})" for i in items]
    )

    system_prompt = (
        "You are a helpful inventory management assistant. "
        "Answer questions about the user's stock, suggest reorder needs, "
        "and provide general inventory advice. Be concise.\n\n"
        f"Current Inventory Snapshot:\n{inventory_context if inventory_context else 'No items yet.'}"
    )

    try:
        client = OpenAI(api_key=AI_API_KEY, base_url=AI_BASE_URL)
        response = client.chat.completions.create(
            model=AI_MODEL,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_query}
            ],
            max_tokens=300
        )
        reply = response.choices[0].message.content
        return jsonify({'reply': reply}), 200
    except Exception as e:
        return jsonify({'error': f'AI service error: {str(e)}'}), 500

if __name__ == '__main__':
    app.run(debug=True, port=5000)
