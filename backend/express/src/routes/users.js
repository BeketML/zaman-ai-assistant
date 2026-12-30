const express = require('express');
const router = express.Router();
const usersService = require('../services/users.js');
const { v4: uuidv4 } = require('uuid');

// Middleware for validation
const validateUser = (req, res, next) => {
  const { email, username } = req.body;
  
  if (!email || !username) {
    return res.status(400).json({
      error: 'Missing required fields',
      required: ['email', 'username']
    });
  }

  // Basic email validation
  const emailRegex = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
  if (!emailRegex.test(email)) {
    return res.status(400).json({
      error: 'Invalid email format'
    });
  }
  
  next();
};

// POST /api/users - Create a new user
router.post('/', validateUser, async (req, res) => {
  try {
    // Check if user with this email already exists
    const existingUser = await usersService.getUserByEmail(req.body.email);
    if (existingUser) {
      return res.status(409).json({
        success: false,
        error: 'User with this email already exists'
      });
    }

    const userData = {
      user_id: req.body.user_id || uuidv4(),
      email: req.body.email,
      username: req.body.username,
      first_name: req.body.first_name || '',
      last_name: req.body.last_name || '',
      avatar_url: req.body.avatar_url || '',
      preferences: req.body.preferences || {},
      settings: req.body.settings || {},
      status: req.body.status || 'active'
    };

    const result = await usersService.createUser(userData);
    res.status(201).json({
      success: true,
      message: 'User created successfully',
      data: result.data
    });
  } catch (error) {
    res.status(500).json({
      success: false,
      error: error.message
    });
  }
});

// GET /api/users/:userId - Get a specific user
router.get('/:userId', async (req, res) => {
  try {
    const user = await usersService.getUser(req.params.userId);
    
    if (!user) {
      return res.status(404).json({
        success: false,
        error: 'User not found'
      });
    }

    res.json({
      success: true,
      data: user
    });
  } catch (error) {
    res.status(500).json({
      success: false,
      error: error.message
    });
  }
});

// GET /api/users/email/:email - Get user by email
router.get('/email/:email', async (req, res) => {
  try {
    const user = await usersService.getUserByEmail(req.params.email);
    
    if (!user) {
      return res.status(404).json({
        success: false,
        error: 'User not found'
      });
    }

    res.json({
      success: true,
      data: user
    });
  } catch (error) {
    res.status(500).json({
      success: false,
      error: error.message
    });
  }
});

// GET /api/users - Get all users (with pagination)
router.get('/', async (req, res) => {
  try {
    const { limit, lastKey } = req.query;
    const result = await usersService.getAllUsers(
      limit ? parseInt(limit) : 50,
      lastKey ? JSON.parse(decodeURIComponent(lastKey)) : null
    );

    res.json({
      success: true,
      data: result.items,
      count: result.count,
      lastEvaluatedKey: result.lastEvaluatedKey
    });
  } catch (error) {
    res.status(500).json({
      success: false,
      error: error.message
    });
  }
});

// PUT /api/users/:userId - Update a user
router.put('/:userId', async (req, res) => {
  try {
    const { userId } = req.params;
    const updateData = req.body;

    // Remove user_id from update data if present
    delete updateData.user_id;

    // Validate email if provided
    if (updateData.email) {
      const emailRegex = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
      if (!emailRegex.test(updateData.email)) {
        return res.status(400).json({
          error: 'Invalid email format'
        });
      }

      // Check if email is already taken by another user
      const existingUser = await usersService.getUserByEmail(updateData.email);
      if (existingUser && existingUser.user_id !== userId) {
        return res.status(409).json({
          success: false,
          error: 'Email is already taken by another user'
        });
      }
    }

    const updatedUser = await usersService.updateUser(userId, updateData);
    
    res.json({
      success: true,
      message: 'User updated successfully',
      data: updatedUser
    });
  } catch (error) {
    res.status(500).json({
      success: false,
      error: error.message
    });
  }
});

// DELETE /api/users/:userId - Delete a user
router.delete('/:userId', async (req, res) => {
  try {
    const result = await usersService.deleteUser(req.params.userId);
    
    res.json({
      success: true,
      message: 'User deleted successfully'
    });
  } catch (error) {
    res.status(500).json({
      success: false,
      error: error.message
    });
  }
});

// GET /api/users/:userId/balance - Get user balance
router.get('/:userId/balance', async (req, res) => {
  try {
    const { userId } = req.params;

    // Check if user exists
    const user = await usersService.getUser(userId);
    if (!user) {
      return res.status(404).json({
        success: false,
        error: 'User not found'
      });
    }

    res.json({
      success: true,
      data: {
        user_id: userId,
        account_balance: user.account_balance || 0,
        username: user.username,
        email: user.email
      }
    });
  } catch (error) {
    res.status(500).json({
      success: false,
      error: error.message
    });
  }
});

// POST /api/users/:userId/balance/init - Initialize user balance
router.post('/:userId/balance/init', async (req, res) => {
  try {
    const { userId } = req.params;
    const { amount } = req.body;

    // Validate amount
    if (amount === undefined || isNaN(amount) || parseFloat(amount) < 0) {
      return res.status(400).json({
        success: false,
        error: 'Amount must be a non-negative number'
      });
    }

    const amountNum = parseFloat(amount);

    // Check if user exists
    const user = await usersService.getUser(userId);
    if (!user) {
      return res.status(404).json({
        success: false,
        error: 'User not found'
      });
    }

    // Force set balance (not add)
    const params = {
      TableName: usersService.tableName,
      Key: {
        user_id: userId
      },
      UpdateExpression: 'SET account_balance = :amount, updated_at = :updatedAt',
      ConditionExpression: 'attribute_exists(user_id)',
      ExpressionAttributeValues: {
        ':amount': amountNum,
        ':updatedAt': new Date().toISOString()
      },
      ReturnValues: 'ALL_NEW'
    };

    const AWS = require('aws-sdk');
    const config = require('../../config.js');
    
    AWS.config.update({
      accessKeyId: config.aws.accessKeyId,
      secretAccessKey: config.aws.secretAccessKey,
      region: config.aws.region
    });

    const dynamodb = new AWS.DynamoDB.DocumentClient();
    const result = await dynamodb.update(params).promise();

    res.json({
      success: true,
      message: 'Balance initialized successfully',
      data: {
        user_id: userId,
        initial_balance: amountNum,
        current_balance: result.Attributes.account_balance
      }
    });
  } catch (error) {
    res.status(500).json({
      success: false,
      error: error.message
    });
  }
});

// POST /api/users/:userId/balance/topup - Add balance to user account
router.post('/:userId/balance/topup', async (req, res) => {
  try {
    const { userId } = req.params;
    const { amount } = req.body;

    // Validate amount
    if (!amount || isNaN(amount) || parseFloat(amount) <= 0) {
      return res.status(400).json({
        success: false,
        error: 'Amount must be a positive number'
      });
    }

    const amountNum = parseFloat(amount);

    // Check if user exists
    const user = await usersService.getUser(userId);
    if (!user) {
      return res.status(404).json({
        success: false,
        error: 'User not found'
      });
    }

    // Add balance to user account
    const updatedUser = await usersService.addBalance(userId, amountNum);

    res.json({
      success: true,
      message: 'Balance topped up successfully',
      data: {
        user_id: userId,
        previous_balance: user.account_balance || 0,
        added_amount: amountNum,
        new_balance: updatedUser.account_balance
      }
    });
  } catch (error) {
    res.status(500).json({
      success: false,
      error: error.message
    });
  }
});

module.exports = router;
