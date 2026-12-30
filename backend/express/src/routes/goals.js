const express = require('express');
const router = express.Router();
const dynamoDBService = require('../dynamodb.js');
const usersService = require('../services/users.js');
const { v4: uuidv4 } = require('uuid');

// Middleware for validation
const validateGoal = (req, res, next) => {
  const { goal_title, user_id, goal_cost, deadline } = req.body;
  
  if (!goal_title || !user_id || !goal_cost || !deadline) {
    return res.status(400).json({
      error: 'Missing required fields',
      required: ['goal_title', 'user_id', 'goal_cost', 'deadline']
    });
  }

  // Validate goal_cost is a positive number
  if (isNaN(goal_cost) || parseFloat(goal_cost) <= 0) {
    return res.status(400).json({
      error: 'goal_cost must be a positive number'
    });
  }

  // Validate goal_cost_collected if provided
  if (req.body.goal_cost_collected && (isNaN(req.body.goal_cost_collected) || parseFloat(req.body.goal_cost_collected) < 0)) {
    return res.status(400).json({
      error: 'goal_cost_collected must be a non-negative number'
    });
  }

  // Validate payment_period_cost if provided
  if (req.body.payment_period_cost && (isNaN(req.body.payment_period_cost) || parseFloat(req.body.payment_period_cost) < 0)) {
    return res.status(400).json({
      error: 'payment_period_cost must be a non-negative number'
    });
  }
  
  next();
};

// POST /api/goals - Create a new goal
router.post('/', validateGoal, async (req, res) => {
  try {
    const goalData = {
      goal_id: uuidv4(),
      user_id: req.body.user_id,
      goal_title: req.body.goal_title,
      goal_cost: parseFloat(req.body.goal_cost),
      goal_cost_collected: req.body.goal_cost_collected ? parseFloat(req.body.goal_cost_collected) : 0,
      deadline: req.body.deadline,
      payment_period: req.body.payment_period || 'monthly',
      payment_period_cost: req.body.payment_period_cost ? parseFloat(req.body.payment_period_cost) : 0,
      completed: req.body.completed || false,
      timestamp: Date.now()
    };

    const result = await dynamoDBService.createGoal(goalData);
    res.status(201).json({
      success: true,
      message: 'Goal created successfully',
      data: result.data
    });
  } catch (error) {
    res.status(500).json({
      success: false,
      error: error.message
    });
  }
});

// GET /api/goals/:goalId - Get a specific goal
router.get('/:goalId', async (req, res) => {
  try {
    const goal = await dynamoDBService.getGoal(req.params.goalId);
    
    if (!goal) {
      return res.status(404).json({
        success: false,
        error: 'Goal not found'
      });
    }

    res.json({
      success: true,
      data: goal
    });
  } catch (error) {
    res.status(500).json({
      success: false,
      error: error.message
    });
  }
});

// GET /api/goals/user/:userId - Get goals by user ID
router.get('/user/:userId', async (req, res) => {
  try {
    const { limit } = req.query;
    const goals = await dynamoDBService.getGoalsByUserId(
      req.params.userId, 
      limit ? parseInt(limit) : 50
    );

    res.json({
      success: true,
      data: goals,
      count: goals.length
    });
  } catch (error) {
    res.status(500).json({
      success: false,
      error: error.message
    });
  }
});

// GET /api/goals - Get all goals (with pagination)
router.get('/', async (req, res) => {
  try {
    const { limit, lastKey } = req.query;
    const result = await dynamoDBService.getAllGoals(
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

// PUT /api/goals/:goalId - Update a goal
router.put('/:goalId', async (req, res) => {
  try {
    const { goalId } = req.params;
    const updateData = req.body;

    // Remove goal_id from update data if present
    delete updateData.goal_id;

    // Validate numeric fields if provided
    if (updateData.target_amount && (isNaN(updateData.target_amount) || parseFloat(updateData.target_amount) <= 0)) {
      return res.status(400).json({
        error: 'target_amount must be a positive number'
      });
    }

    if (updateData.current_amount && (isNaN(updateData.current_amount) || parseFloat(updateData.current_amount) < 0)) {
      return res.status(400).json({
        error: 'current_amount must be a non-negative number'
      });
    }

    if (updateData.monthly_cost && (isNaN(updateData.monthly_cost) || parseFloat(updateData.monthly_cost) < 0)) {
      return res.status(400).json({
        error: 'monthly_cost must be a non-negative number'
      });
    }

    // Convert numeric fields to proper types
    if (updateData.target_amount) updateData.target_amount = parseFloat(updateData.target_amount);
    if (updateData.current_amount) updateData.current_amount = parseFloat(updateData.current_amount);
    if (updateData.monthly_cost) updateData.monthly_cost = parseFloat(updateData.monthly_cost);

    const updatedGoal = await dynamoDBService.updateGoal(goalId, updateData);
    
    res.json({
      success: true,
      message: 'Goal updated successfully',
      data: updatedGoal
    });
  } catch (error) {
    res.status(500).json({
      success: false,
      error: error.message
    });
  }
});

// DELETE /api/goals/:goalId - Delete a goal
router.delete('/:goalId', async (req, res) => {
  try {
    const result = await dynamoDBService.deleteGoal(req.params.goalId);
    
    res.json({
      success: true,
      message: 'Goal deleted successfully'
    });
  } catch (error) {
    res.status(500).json({
      success: false,
      error: error.message
    });
  }
});

// POST /api/goals/:goalId/topup - Topup goal with amount
router.post('/:goalId/topup', async (req, res) => {
  try {
    const { goalId } = req.params;
    const { amount } = req.body;

    // Validate amount
    if (!amount || isNaN(amount) || parseFloat(amount) <= 0) {
      return res.status(400).json({
        success: false,
        error: 'Amount must be a positive number'
      });
    }
    // d563622b-458e-4bc6-b0df-7e3e5cafdcc7
    const amountNum = parseFloat(amount);

    // Get goal to find user_id
    const goal = await dynamoDBService.getGoal(goalId);
    if (!goal) {
      return res.status(404).json({
        success: false,
        error: 'Goal not found'
      });
    }

    // Get user to check balance
    const user = await usersService.getUser(goal.user_id);
    if (!user) {
      return res.status(404).json({
        success: false,
        error: 'User not found'
      });
    }

    // Check if user has sufficient balance
    const currentBalance = user.account_balance || 0;
    if (currentBalance < amountNum) {
      return res.status(400).json({
        success: false,
        error: 'Insufficient balance',
        current_balance: currentBalance,
        required_amount: amountNum
      });
    }

    // Perform transaction: deduct from user balance and add to goal
    const updatedUser = await usersService.deductBalance(goal.user_id, amountNum);
    const updatedGoal = await dynamoDBService.topupGoal(goalId, amountNum);

    const isCompleted = updatedGoal.completed;
    const progress = `${updatedGoal.goal_cost_collected}/${updatedGoal.goal_cost}`;

    res.json({
      success: true,
      message: isCompleted ? 'Goal completed successfully!' : 'Goal topped up successfully',
      data: {
        goal: updatedGoal,
        user_balance: updatedUser.account_balance,
        progress: progress,
        completed: isCompleted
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
