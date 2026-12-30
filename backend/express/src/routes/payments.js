const express = require('express');
const router = express.Router();
const paymentsService = require('../services/payments.js');
const { v4: uuidv4 } = require('uuid');

// Middleware for validation
const validatePayment = (req, res, next) => {
  const { payment_name, user_id, payment_cost, payment_day } = req.body;
  
  if (!payment_name || !user_id || !payment_cost || !payment_day) {
    return res.status(400).json({
      error: 'Missing required fields',
      required: ['payment_name', 'user_id', 'payment_cost', 'payment_day']
    });
  }

  // Validate payment_cost is a positive number
  if (isNaN(payment_cost) || parseFloat(payment_cost) <= 0) {
    return res.status(400).json({
      error: 'payment_cost must be a positive number'
    });
  }

  // Validate payment_day is between 1-31
  const paymentDay = parseInt(payment_day);
  if (isNaN(paymentDay) || paymentDay < 1 || paymentDay > 31) {
    return res.status(400).json({
      error: 'payment_day must be a number between 1 and 31'
    });
  }
  
  next();
};

// POST /api/payments - Create a new payment
router.post('/', validatePayment, async (req, res) => {
  try {
    const paymentData = {
      required_payment_id: req.body.required_payment_id || uuidv4(),
      user_id: req.body.user_id,
      payment_name: req.body.payment_name,
      payment_cost: parseFloat(req.body.payment_cost),
      payment_day: parseInt(req.body.payment_day)
    };

    const result = await paymentsService.createPayment(paymentData);
    res.status(201).json({
      success: true,
      message: 'Payment created successfully',
      data: result.data
    });
  } catch (error) {
    res.status(500).json({
      success: false,
      error: error.message
    });
  }
});

// GET /api/payments/:paymentId - Get a specific payment
router.get('/:paymentId', async (req, res) => {
  try {
    const payment = await paymentsService.getPayment(req.params.paymentId);
    
    if (!payment) {
      return res.status(404).json({
        success: false,
        error: 'Payment not found'
      });
    }

    res.json({
      success: true,
      data: payment
    });
  } catch (error) {
    res.status(500).json({
      success: false,
      error: error.message
    });
  }
});

// GET /api/payments/user/:userId - Get payments by user ID
router.get('/user/:userId', async (req, res) => {
  try {
    const { limit } = req.query;
    const payments = await paymentsService.getPaymentsByUserId(
      req.params.userId, 
      limit ? parseInt(limit) : 50
    );

    res.json({
      success: true,
      data: payments,
      count: payments.length
    });
  } catch (error) {
    res.status(500).json({
      success: false,
      error: error.message
    });
  }
});

// GET /api/payments - Get all payments (with pagination)
router.get('/', async (req, res) => {
  try {
    const { limit, lastKey } = req.query;
    const result = await paymentsService.getAllPayments(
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

// PUT /api/payments/:paymentId - Update a payment
router.put('/:paymentId', async (req, res) => {
  try {
    const { paymentId } = req.params;
    const updateData = req.body;

    // Remove required_payment_id from update data if present
    delete updateData.required_payment_id;

    // Validate payment_cost if provided
    if (updateData.payment_cost && (isNaN(updateData.payment_cost) || parseFloat(updateData.payment_cost) <= 0)) {
      return res.status(400).json({
        error: 'payment_cost must be a positive number'
      });
    }

    // Validate payment_day if provided
    if (updateData.payment_day) {
      const paymentDay = parseInt(updateData.payment_day);
      if (isNaN(paymentDay) || paymentDay < 1 || paymentDay > 31) {
        return res.status(400).json({
          error: 'payment_day must be a number between 1 and 31'
        });
      }
    }

    // Convert numeric fields to proper types
    if (updateData.payment_cost) updateData.payment_cost = parseFloat(updateData.payment_cost);
    if (updateData.payment_day) updateData.payment_day = parseInt(updateData.payment_day);

    const updatedPayment = await paymentsService.updatePayment(paymentId, updateData);
    
    res.json({
      success: true,
      message: 'Payment updated successfully',
      data: updatedPayment
    });
  } catch (error) {
    res.status(500).json({
      success: false,
      error: error.message
    });
  }
});

// DELETE /api/payments/:paymentId - Delete a payment
router.delete('/:paymentId', async (req, res) => {
  try {
    const result = await paymentsService.deletePayment(req.params.paymentId);
    
    res.json({
      success: true,
      message: 'Payment deleted successfully'
    });
  } catch (error) {
    res.status(500).json({
      success: false,
      error: error.message
    });
  }
});

module.exports = router;
