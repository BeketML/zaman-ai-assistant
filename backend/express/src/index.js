const express = require('express');
const cors = require('cors');
const rateLimit = require('express-rate-limit');
const config = require('./config');

const goalsRoutes = require('./routes/goals');
const habitsRoutes = require('./routes/habits');
const usersRoutes = require('./routes/users');
const paymentsRoutes = require('./routes/payments');
const triggerRoutes = require('./routes/trigger');

const app = express();

// CORS configuration
app.use(cors());


// /trigger/payment/:userId
// body: {payment_ids:[]}
// return false/true

// Rate limiting
const limiter = rateLimit({
  windowMs: 15 * 60 * 1000,
  max: 100,
  message: {
    error: 'Too many requests from this IP, please try again later.'
  }
});
app.use(limiter);

// Body parsing middleware
app.use(express.json({ limit: '10mb' }));
app.use(express.urlencoded({ extended: true, limit: '10mb' }));

// Health check endpoint
app.get('/health', (req, res) => {
  res.json({
    status: 'OK',
    timestamp: new Date().toISOString(),
    uptime: process.uptime(),
    environment: config.server.nodeEnv
  });
});

// API routes
app.use('/api/goals', goalsRoutes);
app.use('/api/habits', habitsRoutes);
app.use('/api/users', usersRoutes);
app.use('/api/payments', paymentsRoutes);
app.use('/trigger', triggerRoutes);

// Root endpoint
app.get('/', (req, res) => {
  res.json({
    message: 'Zaman Backend API',
    version: '1.0.0',
    endpoints: {
      health: '/health',
      goals: '/api/goals',
      habits: '/api/habits',
      users: '/api/users',
      payments: '/api/payments',
      trigger: '/trigger'
    }
  });
});

// 404 handler
app.use('*', (req, res) => {
  res.status(404).json({
    success: false,
    error: 'Endpoint not found',
    path: req.originalUrl
  });
});

// Global error handler
app.use((error, req, res, next) => {
  console.error('Global error handler:', error);

  res.status(error.status || 500).json({
    success: false,
    error: config.server.nodeEnv === 'production'
        ? 'Internal server error'
        : error.message,
    ...(config.server.nodeEnv !== 'production' && { stack: error.stack })
  });
});

// Start server
const PORT = config.server.port;
app.listen(PORT, () => {
  console.log(`🚀 Server running on port ${PORT}`);
  console.log(`📊 Environment: ${config.server.nodeEnv}`);
  console.log(`🗄️  DynamoDB Tables:`);
  console.log(`   - Goals: ${config.dynamodb.userGoalsTableName}`);
  console.log(`   - Habits: ${config.dynamodb.userHabitsTableName}`);
  console.log(`   - Users: ${config.dynamodb.userTableName}`);
  console.log(`   - Payments: ${config.dynamodb.userPaymentsTableName}`);
  console.log(`🌍 Region: ${config.aws.region}`);
});

module.exports = app;
