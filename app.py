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
        return {'id': self.id, 'name': self.name, 'quantity': self.quantity, 'price': self.price, 'category': self.category}

# NEW: Order Model
class Order(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    customer_name = db.Column(db.String(100), nullable=False)
    customer_email = db.Column(db.String(100), nullable=False)
    item_name = db.Column(db.String(100), nullable=False)
    quantity = db.Column(db.Integer, nullable=False)
    total_price = db.Column(db.Float, nullable=False)

    def to_dict(self):
        return {'id': self.id, 'customer': self.customer_name, 'item': self.item_name, 'qty': self.quantity, 'total': self.total_price}

@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

with app.app_context():
    db.create_all()
    if not User.query.filter_by(username='admin').first():
        admin = User(username='admin')
        admin.set_password('password123')
        db.session.add(admin)
        db.session.commit()

# --- ADMIN ROUTES ---
@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated: return redirect(url_for('index'))
    if request.method == 'POST':
        user = User.query.filter_by(username=request.form.get('username')).first()
        if user and user.check_password(request.form.get('password')):
            login_user(user)
            return redirect(url_for('index'))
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
    return render_template('index.html')

@app.route('/orders')
@login_required
def view_orders():
    orders = Order.query.all()
    return render_template('orders.html', orders=orders)

# --- STOREFRONT ROUTES (Public) ---
@app.route('/store')
def store():
    items = InventoryItem.query.filter(InventoryItem.quantity > 0).all()
    return render_template('store.html', items=items)

# --- API ROUTES ---
@app.route('/api/items', methods=['GET'])
@login_required
def get_items():
    return jsonify([item.to_dict() for item in InventoryItem.query.all()])

@app.route('/api/items', methods=['POST'])
@login_required
def add_item():
    data = request.get_json()
    if not data or not data.get('name'): return jsonify({'error': 'Name required'}), 400
    item = InventoryItem(name=data['name'], quantity=int(data.get('quantity', 0)), price=float(data.get('price', 0)), category=data.get('category', 'General'))
    db.session.add(item)
    db.session.commit()
    return jsonify(item.to_dict()), 201

@app.route('/api/items/<int:item_id>', methods=['DELETE'])
@login_required
def delete_item(item_id):
    item = InventoryItem.query.get_or_404(item_id)
    db.session.delete(item)
    db.session.commit()
    return jsonify({'message': 'Deleted'}), 200

# NEW: Route to handle customer checkout
@app.route('/api/checkout', methods=['POST'])
def checkout():
    data = request.get_json()
    item = InventoryItem.query.get(data['item_id'])
    
    if not item or item.quantity < data['quantity']:
        return jsonify({'error': 'Item out of stock or invalid quantity'}), 400

    # Deduct stock
    item.quantity -= data['quantity']
    
    # Save order
    new_order = Order(
        customer_name=data['name'],
        customer_email=data['email'],
        item_name=item.name,
        quantity=data['quantity'],
        total_price=item.price * data['quantity']
    )
    db.session.add(new_order)
    db.session.commit()
    
    return jsonify({'message': 'Order placed successfully!'}), 201

@app.route('/api/ai-assistant', methods=['POST'])
@login_required
def ai_assistant():
    data = request.get_json()
    if not AI_API_KEY: return jsonify({'error': 'AI not configured'}), 500
    items = InventoryItem.query.all()
    inv_context = "\n".join([f"- {i.name}: {i.quantity} units" for i in items])
    
    try:
        client = OpenAI(api_key=AI_API_KEY, base_url=AI_BASE_URL)
        response = client.chat.completions.create(
            model=AI_MODEL,
            messages=[{"role": "system", "content": f"You are an inventory assistant. Stock: {inv_context}"}, {"role": "user", "content": data.get('query')}]
        )
        return jsonify({'reply': response.choices[0].message.content}), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/contact', methods=['POST'])
@login_required
def contact_via_brevo():
    data = request.get_json()
    if not os.environ.get('BREVO_API_KEY'): return jsonify({'error': 'Email not configured'}), 500
    url = "https://api.brevo.com/v3/smtp/email"
    headers = {"accept": "application/json", "api-key": os.environ.get('BREVO_API_KEY'), "content-type": "application/json"}
    payload = {
        "sender": {"name": "Inventory Contact Form", "email": GMAIL_USER},
        "to": [{"email": GMAIL_USER, "name": "Admin"}],
        "subject": f"Contact Form: {data.get('name')}",
        "htmlContent": f"<p><b>From:</b> {data.get('name')} ({data.get('email')})</p><p><b>Message:</b><br>{data.get('message')}</p>"
    }
    try:
        res = requests.post(url, json=payload, headers=headers)
        return jsonify({'message': 'Email sent!'}), 201 if res.status_code == 201 else 500
    except Exception as e:
        return jsonify({'error': str(e)}), 500

if __name__ == '__main__':
    app.run(debug=True, port=5000)
