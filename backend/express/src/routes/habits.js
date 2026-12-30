const express = require('express');
const router = express.Router();
const habitsService = require('../services/habits.js');
const { v4: uuidv4 } = require('uuid');

// Middleware for validation
const validateHabit = (req, res, next) => {
  const { habit_description, user_id } = req.body;
  
  if (!habit_description || !user_id) {
    return res.status(400).json({
      error: 'Missing required fields',
      required: ['habit_description', 'user_id']
    });
  }
  
  next();
};

// POST /api/habits - Create a new habit
router.post('/', validateHabit, async (req, res) => {
  try {
    const habitData = {
      habit_id: uuidv4(),
      user_id: req.body.user_id,
      habit_description: req.body.habit_description,
      last_updated: req.body.last_updated || null,
      status: req.body.status || 'active',
      timestamp: Date.now()
    };

    const result = await habitsService.createHabit(habitData);
    res.status(201).json({
      success: true,
      message: 'Habit created successfully',
      data: result.data
    });
  } catch (error) {
    res.status(500).json({
      success: false,
      error: error.message
    });
  }
});

// GET /api/habits/:habitId - Get a specific habit
router.get('/:habitId', async (req, res) => {
  try {
    const habit = await habitsService.getHabit(req.params.habitId);
    
    if (!habit) {
      return res.status(404).json({
        success: false,
        error: 'Habit not found'
      });
    }

    res.json({
      success: true,
      data: habit
    });
  } catch (error) {
    res.status(500).json({
      success: false,
      error: error.message
    });
  }
});

// GET /api/habits/user/:userId - Get habits by user ID
router.get('/user/:userId', async (req, res) => {
  try {
    const { limit } = req.query;
    const habits = await habitsService.getHabitsByUserId(
      req.params.userId, 
      limit ? parseInt(limit) : 50
    );

    res.json({
      success: true,
      data: habits,
      count: habits.length
    });
  } catch (error) {
    res.status(500).json({
      success: false,
      error: error.message
    });
  }
});

// GET /api/habits - Get all habits (with pagination)
router.get('/', async (req, res) => {
  try {
    const { limit, lastKey } = req.query;
    const result = await habitsService.getAllHabits(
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

// PUT /api/habits/:habitId - Update a habit
router.put('/:habitId', async (req, res) => {
  try {
    const { habitId } = req.params;
    const updateData = req.body;

    // Remove habit_id from update data if present
    delete updateData.habit_id;

    // Validate last_updated if provided (should be a timestamp or null)
    if (updateData.last_updated !== undefined && updateData.last_updated !== null) {
      if (isNaN(updateData.last_updated) || updateData.last_updated < 0) {
        return res.status(400).json({
          error: 'last_updated must be a valid timestamp or null'
        });
      }
    }

    const updatedHabit = await habitsService.updateHabit(habitId, updateData);
    
    res.json({
      success: true,
      message: 'Habit updated successfully',
      data: updatedHabit
    });
  } catch (error) {
    res.status(500).json({
      success: false,
      error: error.message
    });
  }
});

// DELETE /api/habits/:habitId - Delete a habit
router.delete('/:habitId', async (req, res) => {
  try {
    const result = await habitsService.deleteHabit(req.params.habitId);
    
    res.json({
      success: true,
      message: 'Habit deleted successfully'
    });
  } catch (error) {
    res.status(500).json({
      success: false,
      error: error.message
    });
  }
});

module.exports = router;
