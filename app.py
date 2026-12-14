import os
import time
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
AI_BASE_URL = os.environ.get('AI_BASE_URL', 'https://api.groq.com/openai/v1')
AI_MODEL = os.environ.get('AI_MODEL', 'llama-3.3-70b-versatile')
LOW_STOCK_THRESHOLD = 5

# --- MODELS ---
class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(100), unique=True, nullable=False)
    email = db.Column(db.String(100), unique=True, nullable=False)
    password_hash = db.Column(db.String(200), nullable=False)
    is_admin = db.Column(db.Boolean, default=False)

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

    @property
    def low_stock(self):
        return self.quantity <= LOW_STOCK_THRESHOLD

    def to_dict(self):
        return {
            'id': self.id, 'name': self.name, 'quantity': self.quantity,
            'price': self.price, 'category': self.category,
            'low_stock': self.low_stock
        }

class Order(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'))
    customer_name = db.Column(db.String(100), nullable=False)
    customer_email = db.Column(db.String(100), nullable=False)
    item_name = db.Column(db.String(100), nullable=False)
    quantity = db.Column(db.Integer, nullable=False)
    total_price = db.Column(db.Float, nullable=False)

@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

with app.app_context():
    db.create_all()
    if not User.query.filter_by(username='admin').first():
        admin = User(username='admin', email='admin@example.com', is_admin=True)
        admin.set_password('password123')
        db.session.add(admin)
        db.session.commit()

# --- PUBLIC HOME (store + search) ---
@app.route('/')
def home():
    q = request.args.get('q', '').strip()
    items = InventoryItem.query.filter(InventoryItem.quantity > 0)
    if q:
        items = items.filter(InventoryItem.name.ilike(f'%{q}%'))
    return render_template('home.html', items=items.all(), query=q)

# --- AUTH ---
@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('index') if current_user.is_admin else url_for('store'))
    if request.method == 'POST':
        user = User.query.filter_by(username=request.form.get('username')).first()
        if user and user.check_password(request.form.get('password')):
            login_user(user)
            return redirect(url_for('index') if user.is_admin else url_for('store'))
        flash('Invalid username or password')
    return render_template('login.html')

@app.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('home'))
    if request.method == 'POST':
        username = request.form.get('username')
        email = request.form.get('email')
        password = request.form.get('password')
        if User.query.filter_by(username=username).first():
            flash('Username already exists')
        elif User.query.filter_by(email=email).first():
            flash('Email already registered')
        else:
            u = User(username=username, email=email, is_admin=False)
            u.set_password(password)
            db.session.add(u)
            db.session.commit()
            flash('Account created! Please log in.')
            return redirect(url_for('login'))
    return render_template('register.html')

@app.route('/logout')
@login_required
def logout():
    logout_user()
    return redirect(url_for('home'))

# --- ADMIN ---
@app.route('/admin')
@login_required
def index():
    if not current_user.is_admin:
        return redirect(url_for('store'))
    return render_template('index.html')

@app.route('/orders')
@login_required
def view_orders():
    if not current_user.is_admin:
        return redirect(url_for('store'))
    return render_template('orders.html', orders=Order.query.all())

# --- CUSTOMER STORE + HISTORY ---
@app.route('/store')
@login_required
def store():
    q = request.args.get('q', '').strip()
    items = InventoryItem.query.filter(InventoryItem.quantity > 0)
    if q:
        items = items.filter(InventoryItem.name.ilike(f'%{q}%'))
    my_orders = Order.query.filter_by(user_id=current_user.id).all()
    return render_template('store.html', items=items.all(), query=q, my_orders=my_orders)

# --- APIs ---
@app.route('/api/items', methods=['GET'])
@login_required
def get_items():
    if not current_user.is_admin: return jsonify({'error': 'Unauthorized'}), 403
    return jsonify([i.to_dict() for i in InventoryItem.query.all()])

@app.route('/api/items', methods=['POST'])
@login_required
def add_item():
    if not current_user.is_admin: return jsonify({'error': 'Unauthorized'}), 403
    d = request.get_json()
    if not d or not d.get('name'): return jsonify({'error': 'Name required'}), 400
    item = InventoryItem(name=d['name'], quantity=int(d.get('quantity', 0)),
                         price=float(d.get('price', 0)), category=d.get('category', 'General'))
    db.session.add(item); db.session.commit()
    return jsonify(item.to_dict()), 201

@app.route('/api/items/<int:item_id>', methods=['DELETE'])
@login_required
def delete_item(item_id):
    if not current_user.is_admin: return jsonify({'error': 'Unauthorized'}), 403
    item = InventoryItem.query.get_or_404(item_id)
    db.session.delete(item); db.session.commit()
    return jsonify({'message': 'Deleted'}), 200

@app.route('/api/checkout', methods=['POST'])
@login_required
def checkout():
    d = request.get_json()
    item = InventoryItem.query.get(d.get('item_id'))
    qty = int(d.get('quantity', 0))
    if not item or qty < 1 or item.quantity < qty:
        return jsonify({'error': 'Item out of stock or invalid quantity'}), 400
    item.quantity -= qty
    order = Order(user_id=current_user.id, customer_name=current_user.username,
                  customer_email=current_user.email, item_name=item.name,
                  quantity=qty, total_price=item.price * qty)
    db.session.add(order); db.session.commit()
    return jsonify({'message': 'Order placed successfully!'}), 201

# --- PUBLIC AI CHAT (for customers) ---
@app.route('/api/ai-assistant', methods=['POST'])
def ai_assistant():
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
            time.sleep(2 ** attempt)

    return jsonify({'error': f'AI error after retries: {last_error}'}), 500

# --- CONTACT EMAIL ---
@app.route('/contact')
def contact_page():
    return render_template('contact.html')

@app.route('/api/contact', methods=['POST'])
def contact_via_brevo():
    d = request.get_json()
    name, email, msg = d.get('name', ''), d.get('email', ''), d.get('message', '')
    if not name or not email or not msg:
        return jsonify({'error': 'All fields are required'}), 400
    key = os.environ.get('BREVO_API_KEY', '')
    if not key:
        return jsonify({'error': 'Email not configured'}), 500
    url = "https://api.brevo.com/v3/smtp/email"
    headers = {"accept": "application/json", "api-key": key, "content-type": "application/json"}
    payload = {
        "sender": {"name": "Contact Form", "email": GMAIL_USER},
        "to": [{"email": GMAIL_USER, "name": "Admin"}],
        "subject": f"Store Contact: {name}",
        "htmlContent": f"<p><b>From:</b> {name} &lt;{email}&gt;</p><p><b>Message:</b><br>{msg}</p>"
    }
    try:
        r = requests.post(url, json=payload, headers=headers)
        if r.status_code == 201:
            return jsonify({'message': 'Message sent successfully!'}), 200
        return jsonify({'error': f'Email failed: {r.text}'}), 500
    except Exception as e:
        return jsonify({'error': f'Email failed: {str(e)}'}), 500

if __name__ == '__main__':
    app.run(debug=True, port=5000)
