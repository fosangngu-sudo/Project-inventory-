import os
import time
import requests
from datetime import datetime
from flask import Flask, request, jsonify, render_template, redirect, url_for, flash
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, login_required, logout_user, current_user
from werkzeug.security import generate_password_hash, check_password_hash
from openai import OpenAI

app = Flask(__name__)
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'change-this-in-production')

DATABASE_URL = os.environ.get('DATABASE_URL', '')
if DATABASE_URL:
    if DATABASE_URL.startswith('postgres://'):
        DATABASE_URL = DATABASE_URL.replace('postgres://', 'postgresql://', 1)
    app.config['SQLALCHEMY_DATABASE_URI'] = DATABASE_URL
else:
    app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///inventory.db'

app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
db = SQLAlchemy(app)

login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = 'login'

GMAIL_USER = os.environ.get('GMAIL_USER', '')
AI_API_KEY = os.environ.get('AI_API_KEY', '')
AI_BASE_URL = os.environ.get('AI_BASE_URL', 'https://api.groq.com/openai/v1')
AI_MODEL = os.environ.get('AI_MODEL', 'openai/gpt-oss-120b')

# --- MODELS ---
class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(100), unique=True, nullable=False)
    email = db.Column(db.String(100), unique=True, nullable=False)
    password_hash = db.Column(db.String(200), nullable=False)
    is_admin = db.Column(db.Boolean, default=False)

    def set_password(self, p): self.password_hash = generate_password_hash(p)
    def check_password(self, p): return check_password_hash(self.password_hash, p)

class InventoryItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    description = db.Column(db.String(255), default='')
    quantity = db.Column(db.Integer, default=0)
    price = db.Column(db.Float, default=0.0)
    category = db.Column(db.String(50), default='General')
    reorder_level = db.Column(db.Integer, default=5)
    image_url = db.Column(db.String(500), default='')

    @property
    def status(self):
        if self.quantity <= 0: return 'Unavailable'
        if self.quantity <= self.reorder_level: return 'Low Stock'
        return 'In Stock'

    def to_dict(self):
        return {
            'id': self.id, 'name': self.name, 'description': self.description or '',
            'quantity': self.quantity, 'price': self.price, 'category': self.category,
            'reorder_level': self.reorder_level, 'status': self.status,
            'image_url': self.image_url or ''
        }

class Order(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'))
    customer_name = db.Column(db.String(100), nullable=False)
    customer_email = db.Column(db.String(100), nullable=False)
    item_name = db.Column(db.String(100), nullable=False)
    quantity = db.Column(db.Integer, nullable=False)
    total_price = db.Column(db.Float, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

class Setting(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    store_name = db.Column(db.String(100), default='Precious Tech')
    currency = db.Column(db.String(20), default='FCFA')
    low_stock_threshold = db.Column(db.Integer, default=5)
    contact_phone = db.Column(db.String(50), default='237670135193')
    contact_email = db.Column(db.String(100), default='fosangngu@gmail.com')

@login_manager.user_loader
def load_user(user_id): return User.query.get(int(user_id))

with app.app_context():
    db.create_all()
    try:
        from sqlalchemy import text
        with db.engine.connect() as conn:
            conn.execute(text("ALTER TABLE inventory_item ADD COLUMN IF NOT EXISTS image_url VARCHAR(500) DEFAULT ''"))
            conn.commit()
    except Exception:
        pass
    if not User.query.filter_by(username='admin').first():
        admin = User(username='admin', email='admin@example.com', is_admin=True)
        admin.set_password('password123')
        db.session.add(admin); db.session.commit()
    if not Setting.query.first():
        db.session.add(Setting()); db.session.commit()

# --- PUBLIC HOME ---
@app.route('/')
def home():
    q = request.args.get('q', '').strip()
    cat = request.args.get('category', '').strip()
    items_query = InventoryItem.query
    if q: items_query = items_query.filter(InventoryItem.name.ilike(f'%{q}%'))
    if cat: items_query = items_query.filter(InventoryItem.category == cat)
    items = items_query.all()
    categories = db.session.query(InventoryItem.category).distinct().all()
    s = Setting.query.first()
    total_products = InventoryItem.query.count()
    total_units = sum(i.quantity for i in InventoryItem.query.all())
    return render_template('home.html', items=items, query=q,
                           categories=[c[0] for c in categories], selected_cat=cat,
                           settings=s, total_products=total_products,
                           total_units=total_units, total_categories=len(categories))

# --- AUTH ---
@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('index') if current_user.is_admin else url_for('store'))
    if request.method == 'POST':
        u = User.query.filter_by(username=request.form.get('username')).first()
        if u and u.check_password(request.form.get('password')):
            login_user(u)
            return redirect(url_for('index') if u.is_admin else url_for('store'))
        flash('Invalid username or password')
    return render_template('login.html')

@app.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated: return redirect(url_for('home'))
    if request.method == 'POST':
        username, email, pw = request.form.get('username'), request.form.get('email'), request.form.get('password')
        if User.query.filter_by(username=username).first(): flash('Username exists')
        elif User.query.filter_by(email=email).first(): flash('Email exists')
        else:
            u = User(username=username, email=email, is_admin=False)
            u.set_password(pw); db.session.add(u); db.session.commit()
            flash('Account created! Log in.'); return redirect(url_for('login'))
    return render_template('register.html')

@app.route('/logout')
@login_required
def logout():
    logout_user(); return redirect(url_for('home'))

# --- CUSTOMER ACCOUNT ---
@app.route('/account')
@login_required
def account():
    my_orders = Order.query.filter_by(user_id=current_user.id).all()
    return render_template('account.html', my_orders=my_orders)

# --- ADMIN ---
@app.route('/admin')
@login_required
def index():
    if not current_user.is_admin: return redirect(url_for('store'))
    items = InventoryItem.query.all()
    orders = Order.query.all()
    s = Setting.query.first()
    threshold = s.low_stock_threshold if s else 5
    total_products = len(items)
    total_stock = sum(i.quantity for i in items)
    low_stock = [i for i in items if i.quantity <= (i.reorder_level or threshold)]
    total_revenue = sum(o.total_price for o in orders)
    return render_template('index.html', items=items, total_products=total_products,
                           total_stock=total_stock, low_stock=low_stock,
                           total_revenue=total_revenue, total_orders=len(orders),
                           settings=s)

@app.route('/orders')
@login_required
def view_orders():
    if not current_user.is_admin: return redirect(url_for('store'))
    return render_template('orders.html', orders=Order.query.all())

@app.route('/customers')
@login_required
def customers():
    if not current_user.is_admin: return redirect(url_for('store'))
    users = User.query.filter_by(is_admin=False).all()
    return render_template('customers.html', users=users)

@app.route('/settings', methods=['GET', 'POST'])
@login_required
def settings():
    if not current_user.is_admin: return redirect(url_for('store'))
    s = Setting.query.first()
    if request.method == 'POST':
        s.store_name = request.form.get('store_name', s.store_name)
        s.currency = request.form.get('currency', s.currency)
        s.low_stock_threshold = int(request.form.get('low_stock_threshold', s.low_stock_threshold))
        s.contact_phone = request.form.get('contact_phone', s.contact_phone)
        s.contact_email = request.form.get('contact_email', s.contact_email)
        db.session.commit()
        flash('Settings saved!')
        return redirect(url_for('settings'))
    return render_template('settings.html', settings=s)

@app.route('/change-password', methods=['POST'])
@login_required
def change_password():
    old_pw = request.form.get('old_password')
    new_pw = request.form.get('new_password')
    if not current_user.check_password(old_pw):
        flash('Old password is incorrect')
    elif len(new_pw) < 4:
        flash('New password must be at least 4 characters')
    else:
        current_user.set_password(new_pw)
        db.session.commit()
        flash('Password changed successfully!')
    return redirect(url_for('account') if not current_user.is_admin else url_for('settings'))

# --- STORE ---
@app.route('/store')
@login_required
def store():
    q = request.args.get('q', '').strip()
    cat = request.args.get('category', '').strip()
    items_query = InventoryItem.query.filter(InventoryItem.quantity > 0)
    if q: items_query = items_query.filter(InventoryItem.name.ilike(f'%{q}%'))
    if cat: items_query = items_query.filter(InventoryItem.category == cat)
    categories = db.session.query(InventoryItem.category).distinct().all()
    my_orders = Order.query.filter_by(user_id=current_user.id).all()
    s = Setting.query.first()
    return render_template('store.html', items=items_query.all(), query=q, my_orders=my_orders,
                           categories=[c[0] for c in categories], selected_cat=cat,
                           settings=s)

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
    item = InventoryItem(
        name=d['name'], description=d.get('description', ''),
        quantity=int(d.get('quantity', 0)), price=float(d.get('price', 0)),
        category=d.get('category', 'General'),
        reorder_level=int(d.get('reorder_level', 5)),
        image_url=d.get('image_url', '')
    )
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
        return jsonify({'error': 'Out of stock or invalid quantity'}), 400
    item.quantity -= qty
    order = Order(user_id=current_user.id, customer_name=current_user.username,
                  customer_email=current_user.email, item_name=item.name,
                  quantity=qty, total_price=item.price * qty)
    db.session.add(order); db.session.commit()
    return jsonify({'message': 'Order placed successfully!'}), 201

@app.route('/api/ai-assistant', methods=['POST'])
def ai_assistant():
    d = request.get_json()
    query = d.get('query', '').strip()
    if not query: return jsonify({'error': 'Query required'}), 400
    if not AI_API_KEY: return jsonify({'error': 'AI not configured'}), 500
    items = InventoryItem.query.filter(InventoryItem.quantity > 0).all()
    stock = "\n".join([f"- {i.name}: {i.quantity} in stock, {i.price:,.0f} FCFA ({i.category}) - {i.description or ''}"
                       for i in items]) or "No items currently in stock."
    system = ("You are a friendly store assistant. Help customers with product availability, "
              "prices in FCFA, descriptions, and categories. Be concise.\n\n"
              f"Current Stock:\n{stock}")
    last_error = None
    for attempt in range(3):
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
            last_error = str(e); time.sleep(2 ** attempt)
    return jsonify({'error': f'AI error: {last_error}'}), 500

@app.route('/contact')
def contact_page(): return render_template('contact.html')

@app.route('/api/contact', methods=['POST'])
def contact_via_brevo():
    d = request.get_json()
    name, email, msg = d.get('name', ''), d.get('email', ''), d.get('message', '')
    if not name or not email or not msg: return jsonify({'error': 'All fields required'}), 400
    key = os.environ.get('BREVO_API_KEY', '')
    if not key: return jsonify({'error': 'Email not configured'}), 500
    url = "https://api.brevo.com/v3/smtp/email"
    headers = {"accept": "application/json", "api-key": key, "content-type": "application/json"}
    payload = {
        "sender": {"name": "Store Contact", "email": GMAIL_USER},
        "to": [{"email": GMAIL_USER, "name": "Admin"}],
        "subject": f"Store Contact: {name}",
        "htmlContent": f"<p><b>From:</b> {name} &lt;{email}&gt;</p><p>{msg}</p>"
    }
    try:
        r = requests.post(url, json=payload, headers=headers)
        return jsonify({'message': 'Message sent!'}), 200 if r.status_code == 201 else 500
    except Exception as e:
        return jsonify({'error': str(e)}), 500

if __name__ == '__main__':
    app.run(debug=True, port=5000)
