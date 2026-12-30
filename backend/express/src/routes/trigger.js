const express = require('express');
const router = express.Router();
const paymentsService = require('../services/payments.js');
const usersService = require('../services/users.js');

// POST /trigger/payment/:userId - Process payments for user
router.post('/payment/:userId', async (req, res) => {
  try {
    const { userId } = req.params;
    const { payment_ids } = req.body;

    // Validate input
    if (!payment_ids || !Array.isArray(payment_ids) || payment_ids.length === 0) {
      return res.json({
        success: false,
        error: 'payment_ids must be a non-empty array'
      });
    }

    // Check if user exists
    const user = await usersService.getUser(userId);
    if (!user) {
      return res.json({
        success: false,
        error: 'User not found'
      });
    }

    // Get payments by IDs
    const payments = await paymentsService.getPaymentsByIds(payment_ids);
    
    if (payments.length === 0) {
      return res.json({
        success: false,
        error: 'No payments found with provided IDs'
      });
    }

    // Calculate total cost
    const totalCost = payments.reduce((sum, payment) => {
      return sum + (parseFloat(payment.payment_cost) || 0);
    }, 0);

    // Check if user has sufficient balance
    const currentBalance = user.account_balance || 0;
    if (currentBalance < totalCost) {
      return res.json({
        success: false,
        error: 'Insufficient balance',
        required: totalCost,
        available: currentBalance
      });
    }

    // Process all payments
    const processedPayments = [];
    let allSuccessful = true;

    for (const payment of payments) {
      try {
        // Check if payment belongs to user
        if (payment.user_id !== userId) {
          console.log(`Payment ${payment.required_payment_id} does not belong to user ${userId}`);
          allSuccessful = false;
          continue;
        }

        // Check if payment is already paid
        if (payment.paid === true) {
          console.log(`Payment ${payment.required_payment_id} is already paid`);
          continue;
        }

        // Process payment
        const processedPayment = await paymentsService.processPayment(payment.required_payment_id);
        processedPayments.push(processedPayment);
        
        console.log(`Payment ${payment.required_payment_id} processed successfully`);
      } catch (error) {
        console.error(`Failed to process payment ${payment.required_payment_id}:`, error);
        allSuccessful = false;
      }
    }

    // Deduct total cost from user balance
    if (processedPayments.length > 0) {
      try {
        const actualCost = processedPayments.reduce((sum, payment) => {
          return sum + (parseFloat(payment.payment_cost) || 0);
        }, 0);

        await usersService.deductBalance(userId, actualCost);
        console.log(`Deducted ${actualCost} from user ${userId} balance`);
      } catch (error) {
        console.error(`Failed to deduct balance for user ${userId}:`, error);
        allSuccessful = false;
      }
    }

    res.json({
      success: allSuccessful && processedPayments.length > 0,
      processed_count: processedPayments.length,
      total_cost: totalCost,
      payments: processedPayments.map(p => ({
        payment_id: p.required_payment_id,
        payment_name: p.payment_name,
        payment_cost: p.payment_cost,
        paid: p.paid,
        paid_at: p.paid_at
      }))
    });

  } catch (error) {
    console.error('Trigger payment error:', error);
    res.json({
      success: false,
      error: error.message
    });
  }
});

module.exports = router;
