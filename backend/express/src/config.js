require('dotenv').config();

module.exports = {
  aws: {
    accessKeyId: process.env.AWS_ACCESS_KEY_ID,
    secretAccessKey: process.env.AWS_SECRET_ACCESS_KEY,
    region: process.env.AWS_REGION || 'eu-central-1'
  },
  server: {
    port: process.env.PORT || 3000,
    nodeEnv: process.env.NODE_ENV || 'development'
  },
  dynamodb: {
    userGoalsTableName: process.env.USER_GOALS_TABLE_NAME || 'user-goals-table',
    userHabitsTableName: process.env.USER_HABITS_TABLE_NAME || 'user-good-habits-table',
    userTableName: process.env.USER_TABLE_NAME || 'user-table',
    userPaymentsTableName: process.env.USER_PAYMENTS_TABLE_NAME || 'user-payments-table'
  }
};
