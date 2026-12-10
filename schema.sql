-- PostgreSQL schema for Muthu 3D Wheel Alignment

CREATE TABLE admin_user (
	id SERIAL NOT NULL, 
	username VARCHAR(80) NOT NULL, 
	password_hash VARCHAR(255) NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (username)
);

CREATE TABLE admin_password_reset (
	id SERIAL NOT NULL,
	admin_user_id INTEGER NOT NULL,
	code_hash VARCHAR(255) NOT NULL,
	expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
	attempts INTEGER NOT NULL,
	last_sent_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (admin_user_id),
	FOREIGN KEY(admin_user_id) REFERENCES admin_user (id) ON DELETE CASCADE
);

CREATE TABLE expense (
	id SERIAL NOT NULL, 
	description VARCHAR(200) NOT NULL, 
	category VARCHAR(80) NOT NULL, 
	amount NUMERIC(10, 2) NOT NULL, 
	expense_date DATE NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	PRIMARY KEY (id)
);
CREATE INDEX ix_expense_expense_date ON expense (expense_date);

CREATE TABLE gallery_image (
	id SERIAL NOT NULL, 
	image_url VARCHAR(1000) NOT NULL, 
	position INTEGER NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (position)
);

CREATE TABLE service (
	id SERIAL NOT NULL, 
	slug VARCHAR(100) NOT NULL, 
	name VARCHAR(120) NOT NULL, 
	description VARCHAR(500) NOT NULL, 
	image_url VARCHAR(500) NOT NULL, 
	base_price NUMERIC(10, 2) NOT NULL, 
	active BOOLEAN NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (slug)
);

CREATE TABLE site_setting (
	key VARCHAR(100) NOT NULL, 
	value VARCHAR(500) NOT NULL, 
	PRIMARY KEY (key)
);

CREATE TABLE booking (
	id SERIAL NOT NULL, 
	booking_id VARCHAR(24) NOT NULL, 
	phone VARCHAR(30) NOT NULL, 
	service_id INTEGER NOT NULL, 
	booking_date DATE NOT NULL, 
	booking_time TIME WITHOUT TIME ZONE NOT NULL, 
	vehicle_model VARCHAR(120), 
	notes VARCHAR(1000), 
	amount NUMERIC(10, 2) NOT NULL, 
	status VARCHAR(20) NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(service_id) REFERENCES service (id)
);
CREATE INDEX ix_booking_booking_date ON booking (booking_date);
CREATE UNIQUE INDEX ix_booking_booking_id ON booking (booking_id);
CREATE INDEX ix_booking_status ON booking (status);

CREATE TABLE income (
	id SERIAL NOT NULL, 
	booking_id INTEGER NOT NULL, 
	amount NUMERIC(10, 2) NOT NULL, 
	description VARCHAR(200) NOT NULL, 
	received_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (booking_id), 
	FOREIGN KEY(booking_id) REFERENCES booking (id)
);
CREATE INDEX ix_income_received_at ON income (received_at);

