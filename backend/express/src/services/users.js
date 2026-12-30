const AWS = require('aws-sdk');
const config = require('../config.js');

// Configure AWS
AWS.config.update({
  accessKeyId: config.aws.accessKeyId,
  secretAccessKey: config.aws.secretAccessKey,
  region: config.aws.region
});

const dynamodb = new AWS.DynamoDB.DocumentClient();

class UsersService {
  constructor() {
    this.tableName = config.dynamodb.userTableName;
  }

  // Create a new user
  async createUser(userData) {
    const params = {
      TableName: this.tableName,
      Item: {
        user_id: userData.user_id,
        email: userData.email,
        username: userData.username,
        first_name: userData.first_name || '',
        last_name: userData.last_name || '',
        avatar_url: userData.avatar_url || '',
        account_balance: userData.account_balance || 0,
        preferences: userData.preferences || {},
        settings: userData.settings || {},
        status: userData.status || 'active',
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString()
      }
    };

    try {
      await dynamodb.put(params).promise();
      return { success: true, data: params.Item };
    } catch (error) {
      throw new Error(`Failed to create user: ${error.message}`);
    }
  }

  // Get user by user_id
  async getUser(userId) {
    const params = {
      TableName: this.tableName,
      Key: {
        user_id: userId
      }
    };

    try {
      const result = await dynamodb.get(params).promise();
      return result.Item;
    } catch (error) {
      throw new Error(`Failed to get user: ${error.message}`);
    }
  }

  // Get user by email
  async getUserByEmail(email) {
    const params = {
      TableName: this.tableName,
      FilterExpression: 'email = :email',
      ExpressionAttributeValues: {
        ':email': email
      }
    };

    try {
      const result = await dynamodb.scan(params).promise();
      return result.Items[0] || null;
    } catch (error) {
      throw new Error(`Failed to get user by email: ${error.message}`);
    }
  }

  // Update user
  async updateUser(userId, updateData) {
    const updateExpression = [];
    const expressionAttributeNames = {};
    const expressionAttributeValues = {};

    // Build update expression dynamically
    Object.keys(updateData).forEach((key, index) => {
      if (key !== 'user_id') { // Don't allow updating user_id
        updateExpression.push(`#${key} = :val${index}`);
        expressionAttributeNames[`#${key}`] = key;
        expressionAttributeValues[`:val${index}`] = updateData[key];
      }
    });

    updateExpression.push('#updated_at = :updatedAt');
    expressionAttributeNames['#updated_at'] = 'updated_at';
    expressionAttributeValues[':updatedAt'] = new Date().toISOString();

    const params = {
      TableName: this.tableName,
      Key: {
        user_id: userId
      },
      UpdateExpression: `SET ${updateExpression.join(', ')}`,
      ExpressionAttributeNames: expressionAttributeNames,
      ExpressionAttributeValues: expressionAttributeValues,
      ReturnValues: 'ALL_NEW'
    };

    try {
      const result = await dynamodb.update(params).promise();
      return result.Attributes;
    } catch (error) {
      throw new Error(`Failed to update user: ${error.message}`);
    }
  }

  // Delete user
  async deleteUser(userId) {
    const params = {
      TableName: this.tableName,
      Key: {
        user_id: userId
      }
    };

    try {
      await dynamodb.delete(params).promise();
      return { success: true, message: 'User deleted successfully' };
    } catch (error) {
      throw new Error(`Failed to delete user: ${error.message}`);
    }
  }

  // Get all users (with pagination)
  async getAllUsers(limit = 50, lastEvaluatedKey = null) {
    const params = {
      TableName: this.tableName,
      Limit: limit
    };

    if (lastEvaluatedKey) {
      params.ExclusiveStartKey = lastEvaluatedKey;
    }

    try {
      const result = await dynamodb.scan(params).promise();
      return {
        items: result.Items,
        lastEvaluatedKey: result.LastEvaluatedKey,
        count: result.Count
      };
    } catch (error) {
      throw new Error(`Failed to get all users: ${error.message}`);
    }
  }

  // Deduct from user account balance
  async deductBalance(userId, amount) {
    // First get the current user to check balance
    const user = await this.getUser(userId);
    if (!user) {
      throw new Error('User not found');
    }

    // Handle case where account_balance might be null or undefined
    let currentBalance = 0;
    if (user.account_balance !== null && user.account_balance !== undefined) {
      currentBalance = parseFloat(user.account_balance) || 0;
    }

    console.log(`Current balance for user ${userId}: ${currentBalance}, trying to deduct: ${amount}`);

    if (currentBalance < amount) {
      throw new Error(`Insufficient balance. Current: ${currentBalance}, Required: ${amount}`);
    }

    const newBalance = currentBalance - amount;

    const params = {
      TableName: this.tableName,
      Key: {
        user_id: userId
      },
      UpdateExpression: 'SET account_balance = :newBalance, updated_at = :updatedAt',
      ConditionExpression: 'attribute_exists(user_id)',
      ExpressionAttributeValues: {
        ':newBalance': newBalance,
        ':updatedAt': new Date().toISOString()
      },
      ReturnValues: 'ALL_NEW'
    };

    try {
      const result = await dynamodb.update(params).promise();
      console.log(`Successfully deducted ${amount} from user ${userId}. New balance: ${result.Attributes.account_balance}`);
      return result.Attributes;
    } catch (error) {
      console.error(`Error deducting balance for user ${userId}:`, error);
      if (error.code === 'ConditionalCheckFailedException') {
        throw new Error('User not found or balance changed');
      }
      throw new Error(`Failed to deduct balance: ${error.message}`);
    }
  }

  // Add to user account balance
  async addBalance(userId, amount) {
    // First get the current user
    const user = await this.getUser(userId);
    if (!user) {
      throw new Error('User not found');
    }

    // Handle case where account_balance might be null or undefined
    let currentBalance = 0;
    if (user.account_balance !== null && user.account_balance !== undefined) {
      currentBalance = parseFloat(user.account_balance) || 0;
    }

    const newBalance = currentBalance + amount;

    console.log(`Adding ${amount} to user ${userId}. Current: ${currentBalance}, New: ${newBalance}`);

    const params = {
      TableName: this.tableName,
      Key: {
        user_id: userId
      },
      UpdateExpression: 'SET account_balance = :newBalance, updated_at = :updatedAt',
      ConditionExpression: 'attribute_exists(user_id)',
      ExpressionAttributeValues: {
        ':newBalance': newBalance,
        ':updatedAt': new Date().toISOString()
      },
      ReturnValues: 'ALL_NEW'
    };

    try {
      const result = await dynamodb.update(params).promise();
      console.log(`Successfully added ${amount} to user ${userId}. New balance: ${result.Attributes.account_balance}`);
      return result.Attributes;
    } catch (error) {
      console.error(`Error adding balance for user ${userId}:`, error);
      if (error.code === 'ConditionalCheckFailedException') {
        throw new Error('User not found');
      }
      throw new Error(`Failed to add balance: ${error.message}`);
    }
  }
}

module.exports = new UsersService();
